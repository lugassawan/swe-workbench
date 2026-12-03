/**
 * Per-session durable storage on disk: where it lives, who may write it, when it is deleted.
 *
 * Pi Durable assumes one writing process per storage and does no cross-process locking, so the
 * lock here is that guarantee. A lock is reclaimed only when its holder is provably gone: same
 * host and no such pid. PID reuse can make a dead holder look alive; that errs towards refusing.
 */
import { createHash, randomUUID } from "node:crypto";
import {
  closeSync, existsSync, mkdirSync, openSync, readdirSync, readFileSync, renameSync, rmdirSync, rmSync,
  statSync, unlinkSync, writeFileSync, writeSync,
} from "node:fs";
import { homedir, hostname } from "node:os";
import { isAbsolute, join } from "node:path";
import { agentDirectory } from "./dispatch-profile-store.ts";

const LOCK_FILE = "lock";
const META_FILE = "meta.json";
const STORAGE_DIRECTORY = "storage";
const SAFE_KEY = /^(?!\.+$)[A-Za-z0-9._-]{1,128}$/;
/** A lock or reclaim guard with no readable holder is abandoned only after this long. */
const ABANDONED_MS = 60_000;
const NO_META_TTL_MS = 24 * 60 * 60 * 1000;
export const ORPHAN_TTL_MS = 14 * 24 * 60 * 60 * 1000;

export interface StoreMeta {
  readonly version: 1;
  readonly sessionFile: string;
  readonly piDurableVersion: string;
  readonly createdAt: number;
  readonly lastOpenedAt: number;
}

export interface DurableStore {
  readonly directory: string;
  readonly storageDirectory: string;
  release(): void;
}

interface Holder { readonly pid: number; readonly hostname: string; readonly nonce: string; }

export function durableRoot(env: NodeJS.ProcessEnv = process.env, home = homedir()): string {
  return join(agentDirectory(env, home), "swe-workbench", "durable");
}

/** The session id when it is already a safe path segment, else its hash. Never a session path. */
export function sessionStorageKey(sessionId: string): string {
  if (!sessionId) throw new Error("durable dispatch needs a session id, and Pi returned an empty one");
  return SAFE_KEY.test(sessionId) ? sessionId : createHash("sha256").update(sessionId).digest("hex");
}

function readJson(path: string): unknown {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return undefined;
  }
}

function olderThan(path: string, ms: number): boolean {
  try {
    return Date.now() - statSync(path).mtimeMs > ms;
  } catch {
    return false;
  }
}

function readHolder(lockPath: string): Holder | undefined {
  const value = readJson(lockPath) as Partial<Holder> | undefined;
  return typeof value?.pid === "number" && typeof value.hostname === "string" ? (value as Holder) : undefined;
}

function isStale(lockPath: string): boolean {
  const holder = readHolder(lockPath);
  if (!holder) return olderThan(lockPath, ABANDONED_MS);
  if (holder.hostname !== hostname()) return false;
  try {
    process.kill(holder.pid, 0);
    return false;
  } catch (error) {
    return (error as NodeJS.ErrnoException).code === "ESRCH";
  }
}

function tryCreate(lockPath: string, holder: Holder): boolean {
  let fd: number;
  try {
    fd = openSync(lockPath, "wx", 0o600);
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "EEXIST") return false;
    throw error;
  }
  try {
    writeSync(fd, JSON.stringify(holder));
  } finally {
    closeSync(fd);
  }
  return true;
}

/** Removes a stale lock under a mkdir guard, so two reclaimers cannot both unlink and both create. */
function reclaim(lockPath: string): void {
  const guard = `${lockPath}.reclaim`;
  try {
    mkdirSync(guard);
  } catch {
    if (olderThan(guard, ABANDONED_MS)) rmdirSync(guard);
    return;
  }
  try {
    if (isStale(lockPath)) unlinkSync(lockPath);
  } finally {
    rmdirSync(guard);
  }
}

function acquireLock(directory: string): () => void {
  const lockPath = join(directory, LOCK_FILE);
  const holder: Holder = { pid: process.pid, hostname: hostname(), nonce: randomUUID() };
  if (!tryCreate(lockPath, holder)) {
    if (isStale(lockPath)) reclaim(lockPath);
    if (!tryCreate(lockPath, holder)) {
      const other = readHolder(lockPath);
      const who = other ? `pid ${other.pid} on ${other.hostname}` : "pid unknown";
      throw new Error(`durable storage is locked by ${who}; another Pi process is using this session (${lockPath})`);
    }
  }
  return () => {
    if (readHolder(lockPath)?.nonce === holder.nonce) rmSync(lockPath, { force: true });
  };
}

function writeAtomic(path: string, text: string): void {
  const temporary = `${path}.${randomUUID()}.tmp`;
  writeFileSync(temporary, text, { mode: 0o600 });
  renameSync(temporary, path);
}

function readMeta(directory: string): StoreMeta | undefined {
  const value = readJson(join(directory, META_FILE)) as Partial<StoreMeta> | undefined;
  return value?.version === 1 && typeof value.sessionFile === "string" ? (value as StoreMeta) : undefined;
}

export function storeExists(root: string, key: string): boolean {
  return existsSync(join(root, key, META_FILE));
}

/** Creates or reopens one session's store and takes its writer lock; throws when it is held. */
export function openStore(
  root: string,
  key: string,
  session: { readonly sessionFile: string; readonly piDurableVersion: string },
): DurableStore {
  const directory = join(root, key);
  const storageDirectory = join(directory, STORAGE_DIRECTORY);
  mkdirSync(directory, { recursive: true, mode: 0o700 });
  const release = acquireLock(directory);
  try {
    const previous = readMeta(directory);
    // The format is experimental, so storage another version wrote is discarded, not migrated.
    if (previous && previous.piDurableVersion !== session.piDurableVersion) {
      rmSync(storageDirectory, { recursive: true, force: true });
    }
    mkdirSync(storageDirectory, { recursive: true, mode: 0o700 });
    const now = Date.now();
    const meta: StoreMeta = {
      version: 1, sessionFile: session.sessionFile, piDurableVersion: session.piDurableVersion,
      createdAt: previous?.createdAt ?? now, lastOpenedAt: now,
    };
    writeAtomic(join(directory, META_FILE), JSON.stringify(meta));
  } catch (error) {
    release();
    throw error;
  }
  return { directory, storageDirectory, release };
}

function isOrphan(directory: string, piDurableVersion: string): boolean {
  const meta = readMeta(directory);
  if (!meta) return olderThan(directory, NO_META_TTL_MS);
  return meta.piDurableVersion !== piDurableVersion
    || (isAbsolute(meta.sessionFile) && !existsSync(meta.sessionFile))
    || Date.now() - meta.lastOpenedAt > ORPHAN_TTL_MS;
}

/** Best effort: deletes stores whose session cannot come back. Never throws, never takes a live one. */
export function sweepOrphans(
  root: string,
  options: { readonly piDurableVersion: string; readonly currentKey?: string },
): void {
  let keys: string[];
  try {
    keys = readdirSync(root);
  } catch {
    return;
  }
  for (const key of keys) {
    if (key === options.currentKey) continue;
    const directory = join(root, key);
    try {
      if (!isOrphan(directory, options.piDurableVersion)) continue;
      const release = acquireLock(directory);
      try {
        rmSync(directory, { recursive: true, force: true });
      } finally {
        release();
      }
    } catch {
      // Held, unreadable, or raced with another sweeper: leave it for a later session.
    }
  }
}
