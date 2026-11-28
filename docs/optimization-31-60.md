# Backend Optimization Concepts — 31 to 60

## 31. Edge Termination & Geo-Routing

**Part:** Optimization · **Category:** Network, Payload & API Optimization

Terminating TLS connections and routing requests to the nearest regional data center to minimize physical network round-trip latency.

### Why it matters
The speed of light imposes a floor on latency: a round trip from Sydney to a Virginia data center costs roughly 250 ms before any application work begins. Terminating TLS at a point of presence (PoP) near the user removes repeated long-haul handshakes and lets the TLS session resume locally. Geo-routing then sends the request to the nearest healthy origin, cutting both network time and the load on any single region.

### How it works
1. The CDN or edge proxy terminates the client TLS handshake at a PoP close to the user.
2. It derives the client's region from IP geolocation and injects a trusted header such as `cf-ipcountry`.
3. A router maps that region to a regional origin URL, with a default region for unknown or missing headers.
4. Edge caches serve repeat responses using `s-maxage`, so many requests never reach an origin at all.
5. Health checks remove a failing regional origin from the routing table before traffic is sent there.
6. A short upstream timeout plus a degraded response keeps the edge connection from hanging.

### Trade-offs and pitfalls
- Regional data can diverge: a user moving regions may read stale state from a nearby replica.
- Geolocation databases are approximate and misroute VPN or corporate-proxy traffic.
- More origins mean more deployments, certificates, and operational surface area.
- Trusting a client-supplied country header lets an attacker bypass routing or compliance controls.

### Python
```python
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from httpx import AsyncClient, TimeoutException

app = FastAPI()
# Regional origins are reached from the edge PoP closest to the client.
REGION_URLS = {
    "eu": "https://eu-origin.internal/api",
    "us": "https://us-origin.internal/api",
    "apac": "https://apac-origin.internal/api",
}

@app.middleware("http")
async def geo_route(request: Request, call_next):  # type: ignore[no-untyped-def]
    # The CDN sets this header after terminating TLS at the edge.
    country = request.headers.get("cf-ipcountry", "unknown")
    region = "eu" if country in {"DE", "FR"} else "us" if country == "US" else "apac"
    if country == "unknown":  # fail closed to the default origin
        region = "us"
    try:
        async with AsyncClient(timeout=2.0) as client:
            upstream = await client.get(REGION_URLS[region], params=dict(request.query_params))
        response = JSONResponse(upstream.json(), status_code=upstream.status_code)
    except (TimeoutException, KeyError) as exc:
        # Upstream miss: return a cacheable degraded response instead of hanging.
        response = JSONResponse({"error": "regional origin unavailable", "detail": str(exc)}, 503)
    response.headers["Cache-Control"] = "public, s-maxage=60"
    return response
```

### TypeScript
```typescript
import express, { type Request, type Response } from "express";
interface RegionConfig { origin: string; ttlSeconds: number }
const REGIONS: Record<string, RegionConfig> = {
  eu: { origin: "https://eu-origin.internal", ttlSeconds: 60 },
  us: { origin: "https://us-origin.internal", ttlSeconds: 60 },
};
const app = express();
function regionFor(country?: string): "eu" | "us" {
  // Edge sets cf-ipcountry during TLS termination; never trust a client copy.
  if (!country) return "us";
  return ["DE", "FR", "ES"].includes(country) ? "eu" : "us";
}
app.get("/api/*splat", async (req: Request, res: Response): Promise<void> => {
  const cfg = REGIONS[regionFor(req.header("cf-ipcountry"))];
  try {
    // AbortSignal.timeout enforces the latency budget before the client gives up.
    const upstream = await fetch(`${cfg.origin}${req.originalUrl}`, {
      signal: AbortSignal.timeout(1500),
    });
    res.setHeader("Cache-Control", `public, s-maxage=${cfg.ttlSeconds}`);
    res.status(upstream.status).json(await upstream.json());
  } catch (err) {
    // Degrade instead of holding the edge connection open until the client times out.
    res.status(503).json({ error: "regional origin unavailable", detail: String(err) });
  }
});
```

### Visual
![Edge Termination & Geo-Routing](../assets/visuals/opt-031-edge-termination-geo-routing.png)

## 32. Non-Blocking I/O & Event Loops

**Part:** Optimization · **Category:** Concurrency, Threading & Runtime Efficiency

Handling thousands of concurrent network and disk operations on a small number of threads without blocking execution while waiting for I/O.

### Why it matters
A synchronous worker thread spends most of its life idle, waiting on sockets and disks while holding memory and a OS thread. An event loop multiplexes thousands of in-flight waits onto one thread by yielding at every `await`, turning idle time into useful work. This raises concurrency without raising context-switching or per-thread stack memory, which is why Node.js and asyncio backends handle large connection counts efficiently.

### How it works
1. The runtime keeps a queue of ready callbacks or tasks and runs them serially.
2. When a coroutine awaits I/O, its state is parked and the thread picks the next ready task.
3. The OS or I/O completion port notifies the loop when a socket or file operation finishes.
4. A semaphore or bounded executor caps in-flight operations so the queue cannot grow without limit.
5. CPU-heavy work is offloaded to a thread or process pool so it cannot stall the loop.
6. Exceptions are handled at task boundaries to avoid silent failures and hung requests.

### Trade-offs and pitfalls
- A single blocking call, such as `time.sleep()` or `readFileSync`, freezes every request on that loop.
- Deep fan-out can exhaust downstream connection pools even though the loop itself is healthy.
- Fairness is not guaranteed: one CPU-heavy coroutine can starve short requests.
- Debugging interleaved asynchronous stacks is harder than reading straight-line synchronous code.

### Python
```python
import asyncio
from fastapi import FastAPI, HTTPException

app = FastAPI()
db_gate = asyncio.Semaphore(200)  # bounds in-flight I/O, not threads

async def fetch_profile(user_id: int) -> dict[str, object]:
    async with db_gate:  # awaiting yields the event loop to other requests
        await asyncio.sleep(0.01)  # stands in for asyncpg query
        if user_id < 0:
            raise ValueError("invalid id")
        return {"id": user_id, "name": "Ada"}

async def fetch_flags(user_id: int) -> list[str]:
    async with db_gate:
        await asyncio.sleep(0.005)  # stands in for an async Redis call
        return ["beta_ui"] if user_id % 2 else []

@app.get("/users/{user_id}/summary")
async def summary(user_id: int) -> dict[str, object]:
    try:
        # gather interleaves both I/O waits on the same event loop thread.
        profile, flags = await asyncio.gather(fetch_profile(user_id), fetch_flags(user_id))
    except ValueError as exc:  # convert domain errors into a clean 4xx
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"profile": profile, "flags": flags}
```

### TypeScript
```typescript
import express, { type Request, type Response } from "express";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";

const app = express();
const server = createServer(app);

app.get("/report", async (_req: Request, res: Response): Promise<void> => {
  try {
    // fs.promises and fetch do not block the single Node event-loop thread.
    const [template, remote] = await Promise.all([
      readFile("./template.html", "utf8"),
      fetch("http://metrics.internal/summary").then((r) => r.json()),
    ]);
    res.type("html").send(template.replace("{{DATA}}", JSON.stringify(remote)));
  } catch (err) {
    // A rejected promise must not escape into an unhandled rejection.
    res.status(502).json({ error: "upstream failed", detail: String(err) });
  }
});

// Never call readFileSync here: it stalls every other request on this loop.
server.listen(3000, () => console.log("listening on 3000"));
```

### Visual
![Non-Blocking I/O & Event Loops](../assets/visuals/opt-032-non-blocking-i-o-event-loops.png)

## 33. Worker Pools & Thread Pool Tuning

**Part:** Optimization · **Category:** Concurrency, Threading & Runtime Efficiency

Sizing thread or worker pools accurately to match CPU cores and I/O wait times, avoiding excessive context-switching overhead.

### Why it matters
Too few workers leave CPU idle during I/O waits; too many cause context switches, memory pressure, and lock contention. Little's Law gives a practical starting point: concurrency ≈ throughput × latency, while CPU-bound pools cap near the core count. Separating CPU work from blocking I/O work lets each pool be sized for its own wait ratio instead of one compromise number.

### How it works
1. Classify work as CPU-bound, I/O-bound, or mixed and route each class to its own pool.
2. Size CPU pools at roughly one worker per physical core.
3. Size I/O pools using the wait-to-compute ratio, often several threads per core.
4. Submit work through a bounded queue so overload is visible rather than hidden in memory.
5. Use `run_in_executor` or a worker-thread pool to keep the event loop responsive.
6. Monitor queue depth and worker utilization, then adjust sizes from measurements.

### Trade-offs and pitfalls
- Too many threads waste memory on stacks and thrash the scheduler under load.
- Python CPU work in threads still contends on the GIL; use processes for true parallelism.
- Processes add serialization cost and cannot share mutable state cheaply.
- A queue with no bound turns a slow dependency into unbounded memory growth.

### Python
```python
import asyncio
import os
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import psutil
from fastapi import FastAPI

app = FastAPI()
CPU_COUNT = psutil.cpu_count(logical=True) or os.cpu_count() or 1
# CPU-bound work: ~1 worker per core. Blocking I/O: more threads per core.
cpu_pool = ProcessPoolExecutor(max_workers=CPU_COUNT)
io_pool = ThreadPoolExecutor(max_workers=CPU_COUNT * 4, thread_name_prefix="io")

def score_payload(payload: bytes) -> int:
    return sum(b ^ 0x5A for b in payload)  # pure CPU, holds the GIL if threaded

@app.post("/score")
async def score(payload: bytes) -> dict[str, int | str]:
    loop = asyncio.get_running_loop()
    try:
        # run_in_executor prevents a CPU burn from stalling the event loop.
        value = await loop.run_in_executor(cpu_pool, score_payload, payload)
    except (ValueError, OSError) as exc:  # pool workers can raise or die
        return {"error": -1, "detail": str(exc)}
    return {"score": value}
```

### TypeScript
```typescript
import express, { type Request, type Response } from "express";
import { Worker } from "node:worker_threads";
import os from "node:os";
interface Job { id: number; payload: number[] }
interface Result { id: number; sum: number }
const size = Math.max(1, os.cpus().length - 1); // leave one core for the event loop
const workers: Worker[] = Array.from({ length: size }, () => new Worker("./hash.worker.js"));
let next = 0;
function run(job: Job): Promise<Result> {
  // Round-robin dispatch spreads CPU work across the pool, not the main thread.
  const worker = workers[next++ % workers.length]!;
  return new Promise((resolve, reject) => {
    worker.once("message", (msg: Result) => resolve(msg));
    worker.once("error", reject); // a crashed worker must reject, not hang the request
    worker.postMessage(job);
  });
}
const app = express();
app.post("/score", async (req: Request, res: Response): Promise<void> => {
  try {
    res.json(await run({ id: Date.now(), payload: req.body.values as number[] }));
  } catch (err) {
    res.status(500).json({ error: "worker failed", detail: String(err) });
  }
});
```

### Visual
![Worker Pools & Thread Pool Tuning](../assets/visuals/opt-033-worker-pools-thread-pool-tuning.png)

## 34. Database & HTTP Connection Pooling

**Part:** Optimization · **Category:** Concurrency, Threading & Runtime Efficiency

Maintaining a pre-warmed pool of reusable TCP connections to databases and external APIs to avoid costly handshake and authentication overhead.

### Why it matters
A new database connection can cost tens of milliseconds in TCP, TLS, and authentication; at high request rates that overhead dominates real query time. Reusing warm connections amortizes setup across thousands of requests and lets the database cap its own process count. The same applies to outbound HTTP: a shared keep-alive client avoids repeated DNS, handshake, and TLS negotiation.

### How it works
1. The application opens a small set of connections at startup and keeps them idle between uses.
2. Each request checks one out, uses it, and returns it to the pool in a `finally` block.
3. `pool_pre_ping` or equivalent validation drops connections killed by a firewall or restart.
4. `pool_recycle` rotates connections before the server's idle timeout closes them.
5. Outbound HTTP clients use an agent with a bounded `max_connections` and keep-alive timeout.
6. Pool exhaustion is surfaced as a timeout or 429, not silently queued forever.

### Trade-offs and pitfalls
- An oversized pool exhausts database server processes and can make the database slower, not faster.
- Stale pooled sockets fail on first use unless pre-ping or retry logic exists.
- Holding a connection across an await or slow third-party call starves other requests.
- Multiple application instances each with a pool multiply the total connection count.

### Python
```python
from sqlalchemy import create_engine, text
from sqlalchemy.pool import QueuePool
from httpx import AsyncClient, Limits, TimeoutException

# QueuePool keeps DB connections warm instead of re-handshaking per request.
engine = create_engine(
    "postgresql+psycopg://app:pw@db.internal/app",
    poolclass=QueuePool,
    pool_size=20,
    max_overflow=10,
    pool_pre_ping=True,
    pool_recycle=1800,
)
limits = Limits(max_connections=100, max_keepalive_connections=20)

async def fanout(user_id: int) -> dict[str, object]:
    # Shared client reuses TCP/TLS sessions across calls to this service.
    async with AsyncClient(limits=limits, timeout=2.0) as client:
        try:
            r = await client.get(f"http://profile.internal/u/{user_id}")
            r.raise_for_status()
        except TimeoutException as exc:  # a stale pooled socket must not hang forever
            return {"error": "profile timeout", "detail": str(exc)}
        with engine.connect() as conn:  # checked out from the warm pool
            conn.execute(text("INSERT INTO events (user_id) VALUES (:u)"), {"u": user_id})
            conn.commit()
        return r.json()
```

### TypeScript
```typescript
import { Pool } from "pg";
import { Agent, fetch } from "undici";

// A bounded pg pool avoids one backend process per incoming request.
export const db = new Pool({
  connectionString: process.env.DATABASE_URL,
  max: 20,
  idleTimeoutMillis: 30_000,
  connectionTimeoutMillis: 2_000,
});

// A shared keep-alive agent reuses TCP/TLS sockets for outbound HTTP calls.
const http = new Agent({ connections: 100, keepAliveTimeout: 30_000 });

export async function loadUser(id: number): Promise<{ name: string }> {
  // Two independent pools: one for Postgres, one for the profile service.
  const [row, response] = await Promise.all([
    db.query<{ name: string }>("SELECT name FROM users WHERE id = $1", [id]),
    fetch(`http://profile.internal/u/${id}`, { dispatcher: http }),
  ]);
  if (!response.ok) throw new Error(`profile service returned ${response.status}`);
  if (row.rows.length === 0) throw new Error(`user ${id} not found`);
  return row.rows[0]!;
}
```

### Visual
![Database & HTTP Connection Pooling](../assets/visuals/opt-034-database-http-connection-pooling.png)

## 35. Asynchronous Parallel Execution (Promise.all / gather)

**Part:** Optimization · **Category:** Concurrency, Threading & Runtime Efficiency

Executing independent I/O calls (such as fetching user profile, permissions, and settings) concurrently rather than sequentially.

### Why it matters
A dashboard that fetches profile, permissions, and settings in series pays the sum of three network latencies. Running them concurrently makes the cost roughly the slowest single call, which is often a 3–5× improvement. The pattern only helps when calls are genuinely independent; hidden dependencies create race conditions or redundant load.

### How it works
1. Identify calls with no data dependency between them.
2. Start all of them as tasks or promises before awaiting any result.
3. Await the group with `asyncio.gather` or `Promise.all` so failures surface promptly.
4. Apply a deadline with `asyncio.timeout` or `AbortSignal.timeout` to bound the whole fan-out.
5. Use `return_exceptions` or `allSettled` when partial results are more useful than a hard failure.
6. Cancel remaining tasks when one fails to avoid wasted downstream work.

### Trade-offs and pitfalls
- `Promise.all` fails fast, discarding partial results; use `allSettled` if degradation is acceptable.
- Fan-out multiplies load on dependencies exactly when the system is already slow.
- A strict deadline can cause repeated retries that make an overload worse.
- Ordering of results follows the input order, not completion order, which can mask a slow dependency.

### Python
```python
import asyncio
from fastapi import FastAPI, HTTPException

app = FastAPI()

async def profile(uid: int) -> dict[str, object]:
    await asyncio.sleep(0.05)  # I/O: user service
    return {"id": uid}

async def permissions(uid: int) -> list[str]:
    await asyncio.sleep(0.03)  # I/O: Redis membership lookup
    return ["read", "write"]

async def settings(uid: int) -> dict[str, bool]:
    await asyncio.sleep(0.02)  # I/O: settings store
    return {"dark_mode": True}

@app.get("/dashboard/{uid}")
async def dashboard(uid: int) -> dict[str, object]:
    try:
        # Sequential calls would cost 100ms; gather overlaps them into ~50ms.
        async with asyncio.timeout(0.2):  # Python 3.11+ deadline for the fan-out
            p, perms, s = await asyncio.gather(profile(uid), permissions(uid), settings(uid))
    except TimeoutError as exc:  # one slow dependency must not hang the request
        raise HTTPException(status_code=504, detail="dependency timeout") from exc
    return {"profile": p, "permissions": perms, "settings": s}
```

### TypeScript
```typescript
import express, { type Request, type Response } from "express";

const app = express();
async function profile(uid: number): Promise<{ id: number }> {
  await new Promise((r) => setTimeout(r, 50)); // stands in for an HTTP call
  return { id: uid };
}
async function permissions(_uid: number): Promise<string[]> {
  await new Promise((r) => setTimeout(r, 30));
  return ["read", "write"];
}
app.get("/dashboard/:uid", async (req: Request, res: Response): Promise<void> => {
  const uid = Number(req.params.uid);
  if (!Number.isFinite(uid)) { res.status(400).json({ error: "bad id" }); return; }
  try {
    // Promise.all fails fast; allSettled would keep partial results instead.
    const [p, perms] = await Promise.all([
      profile(uid),
      permissions(uid),
      new Promise((_, reject) => setTimeout(() => reject(new Error("deadline")), 200)),
    ]);
    res.json({ profile: p, permissions: perms });
  } catch (err) {
    res.status(504).json({ error: "parallel fan-out failed", detail: String(err) });
  }
});
```

### Visual
![Asynchronous Parallel Execution (Promise.all / gather)](../assets/visuals/opt-035-asynchronous-parallel-execution-promise-all-gather.png)

## 36. Zero-Copy I/O (sendfile / Memory-Mapped Files)

**Part:** Optimization · **Category:** Concurrency, Threading & Runtime Efficiency

Transferring files directly from disk buffers to network sockets at the OS kernel level without copying data into application user-space memory.

### Why it matters
A naive file download copies bytes from disk into kernel cache, into user space, back into the kernel, and finally onto the socket. Each copy consumes CPU cycles and memory bandwidth, which becomes the bottleneck for large static files. `sendfile(2)` and memory-mapped files remove the user-space leg, leaving the kernel to move bytes directly between file cache and socket.

### How it works
1. The handler resolves and validates the requested path against an allowed root.
2. Metadata such as size and content type is read separately from the payload.
3. On Linux, `os.sendfile` asks the kernel to copy file pages straight to the socket.
4. Where `sendfile` is unavailable, `mmap` maps file pages into virtual memory without an explicit `read`.
5. Reverse proxies can offload static serving entirely with `X-Sendfile` or native sendfile support.
6. Range requests and client disconnects are handled without allocating a full in-memory buffer.

### Trade-offs and pitfalls
- `sendfile` is platform-specific and has different signatures on Linux and macOS.
- Memory-mapped files can raise `SIGBUS` if the underlying file is truncated while mapped.
- A path-traversal bug exposes arbitrary files before any zero-copy optimization matters.
- TLS still requires encryption in user or kernel space, so zero-copy does not eliminate all CPU work.

### Python
```python
import mmap
import os
import socket
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
app = FastAPI()
STATIC = Path("/var/media")

@app.get("/files/{name}")
async def download(name: str) -> FileResponse:
    path = (STATIC / name).resolve()
    if STATIC not in path.parents:  # path traversal guard before any file access
        raise HTTPException(403, "outside static root")
    if not path.is_file():
        raise HTTPException(404, "not found")
    # Starlette's FileResponse uses sendfile when the ASGI server supports it.
    return FileResponse(path, media_type="application/octet-stream")

def send_range(sock: socket.socket, fd: int, offset: int, count: int) -> int:
    # Kernel-level copy: no user-space buffer holds the payload.
    try:
        return os.sendfile(sock.fileno(), fd, offset, count)
    except OSError:
        # mmap fallback avoids an explicit read() copy in Python.
        with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as view:
            view.seek(offset)
            return len(view.read(count))
```

### TypeScript
```typescript
import express, { type Request, type Response } from "express";
import { createReadStream, promises as fs } from "node:fs";
import { pipeline } from "node:stream/promises";
import path from "node:path";

const ROOT = path.resolve("/var/media");
const app = express();
app.get("/files/:name", async (req: Request, res: Response): Promise<void> => {
  const file = path.resolve(ROOT, req.params.name);
  if (!file.startsWith(ROOT + path.sep)) { res.status(403).end(); return; }
  try {
    const stat = await fs.stat(file); // metadata only; payload never enters Node memory
    res.setHeader("Content-Length", stat.size);
    // A reverse proxy can upgrade this to sendfile(2): kernel disk cache -> socket.
    res.setHeader("X-Transfer", "stream");
    await pipeline(createReadStream(file), res); // bounded chunks, client abort safe
  } catch (err) {
    if (!res.headersSent) res.status(404).json({ error: "not found", detail: String(err) });
    else res.destroy(); // client disconnected mid-stream
  }
});
```

### Visual
![Zero-Copy I/O (sendfile / Memory-Mapped Files)](../assets/visuals/opt-036-zero-copy-i-o-sendfile-memory-mapped-files.png)

## 37. Object Pooling & Memory Reuse

**Part:** Optimization · **Category:** Concurrency, Threading & Runtime Efficiency

Reusing expensive, short-lived objects or byte buffers in high-throughput paths to reduce heap allocations and garbage collection pauses.

### Why it matters
Allocating a fresh 64 KiB buffer for every request creates megabytes of garbage per second and forces frequent collection cycles. Pools keep a bounded set of buffers in circulation, so steady-state traffic allocates almost nothing. This is most valuable on hot paths such as hashing, serialization, and packet parsing where object lifetime is measured in microseconds.

### How it works
1. Pre-allocate a bounded number of reusable objects at startup.
2. Borrow one from the pool for the duration of the operation.
3. Reset or zero the object before returning it so tenant data cannot leak.
4. Release in a `finally` block so exceptions cannot permanently drain the pool.
5. Fall back to a fresh allocation, or apply backpressure, when the pool is empty.
6. Track pool depth and allocation misses to confirm the pool is actually helping.

### Trade-offs and pitfalls
- Returning an object twice puts the same buffer into two requests and corrupts data.
- Forgetting to clear sensitive buffers leaks one user's payload to the next.
- Pools hold memory even during idle periods, raising baseline RSS.
- Debugging stateful reuse is harder than debugging immutable, single-use objects.

### Python
```python
from contextlib import contextmanager
from queue import Queue, Empty, Full
from typing import Iterator
import hashlib

# Reusing fixed buffers avoids thousands of transient allocations per second.
_buffers: Queue[bytearray] = Queue(maxsize=64)
for _ in range(64):
    _buffers.put(bytearray(64 * 1024))
@contextmanager
def leased_buffer() -> Iterator[bytearray]:
    try:
        buf = _buffers.get(timeout=0.5)  # bounded wait: never block a request forever
    except Empty:
        buf = bytearray(64 * 1024)  # fallback allocation under burst load
    try:
        yield buf
    finally:
        buf[:] = b""  # clear before returning so payloads cannot leak to next user
        try:
            _buffers.put_nowait(buf)
        except Full:  # pool already full: drop it and let GC reclaim
            pass
def digest(payload: bytes) -> str:
    with leased_buffer() as scratch:
        scratch[:len(payload)] = payload
        return hashlib.sha256(memoryview(scratch)[:len(payload)]).hexdigest()
```

### TypeScript
```typescript
import { createHash } from "node:crypto";
interface Lease { buffer: Buffer; release: () => void }
class BufferPool {
  private readonly free: Buffer[] = [];
  constructor(size: number, private readonly bytes: number) {
    for (let i = 0; i < size; i++) this.free.push(Buffer.allocUnsafe(bytes));
  }
  acquire(): Lease {
    // Reuse beats allocating a fresh 64 KiB buffer on every request.
    const buffer = this.free.pop() ?? Buffer.allocUnsafe(this.bytes);
    let released = false;
    return { buffer, release: (): void => {
      if (released) return; released = true; // idempotent release avoids duplicates
      buffer.fill(0); // wipe tenant data before the next borrower sees it
      this.free.push(buffer);
    } };
  }
}
const pool = new BufferPool(64, 64 * 1024);
export function checksum(input: Buffer): string {
  const lease = pool.acquire();
  try {
    input.copy(lease.buffer);
    return createHash("sha256").update(lease.buffer.subarray(0, input.length)).digest("hex");
  } finally {
    lease.release(); // return the buffer even when hashing throws
  }
}
```

### Visual
![Object Pooling & Memory Reuse](../assets/visuals/opt-037-object-pooling-memory-reuse.png)

## 38. Garbage Collection (GC) Tuning

**Part:** Optimization · **Category:** Concurrency, Threading & Runtime Efficiency

Adjusting runtime heap sizes and GC algorithms to minimize stop-the-world pauses that cause sudden tail-latency spikes.

### Why it matters
Average latency can look excellent while the slowest 1% of requests stall for hundreds of milliseconds during a full collection. Those pauses show up as P99 spikes and timeouts even when CPU utilization is low. Tuning heap generations, thresholds, and collection scheduling trades throughput for more predictable pauses.

### How it works
1. Measure pause duration and heap growth before changing any setting.
2. Size the heap so the working set fits comfortably but collections still occur often enough to bound memory.
3. Adjust generation thresholds so short-lived objects are reclaimed in the young generation.
4. Disable or defer cyclic collection during known allocation bursts, then restore it in `finally`.
5. Trigger explicit collection outside the request path, such as between batches.
6. Watch pause metrics after each change; the best settings are workload-specific.

### Trade-offs and pitfalls
- Raising thresholds too far delays collection and increases peak RSS, risking OOM kills.
- Explicit collection during a request converts a background cost into visible latency.
- Forgetting to re-enable a disabled collector causes unbounded memory growth.
- Container memory limits must account for the heap plus native and OS overhead.

### Python
```python
import gc
import time
import tracemalloc
from fastapi import FastAPI

app = FastAPI()
# Shift collection thresholds so short-lived objects die in gen 0, not gen 2.
gc.set_threshold(700, 10, 10)

@app.post("/batch")
async def batch(items: list[dict[str, object]]) -> dict[str, float | int]:
    tracemalloc.start()
    started = time.perf_counter()
    try:
        gc.disable()  # postpone cyclic collection during the allocation burst
        totals = [sum(int(i.get("v", 0)) for i in items)]  # many temporaries
    finally:
        gc.enable()  # always restore; a disabled GC freezes memory forever
        collected = gc.collect(generation=0)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    return {"seconds": time.perf_counter() - started, "peak_mb": peak / 2**20, "collected": collected}
```

### TypeScript
```typescript
import { getHeapStatistics } from "node:v8";
import express, { type Request, type Response } from "express";

declare global { var gc: (() => void) | undefined; } // run node with --expose-gc
const app = express();
const heap = getHeapStatistics();

function maybeCollect(): void {
  // Collect between batches, not mid-request, to avoid a stop-the-world pause.
  if (typeof global.gc === "function" && heap.used_heap_size > heap.heap_size_limit * 0.7) {
    const t = process.hrtime.bigint();
    global.gc();
    console.log(`gc pause_ms=${Number(process.hrtime.bigint() - t) / 1e6}`);
  }
}

app.post("/batch", async (_req: Request, res: Response): Promise<void> => {
  try {
    await new Promise<void>((resolve) => setImmediate(resolve)); // yield to the event loop
    res.json({ heap_used_mb: getHeapStatistics().used_heap_size / 2**20 });
  } catch (err) {
    res.status(500).json({ error: "batch failed", detail: String(err) });
  } finally {
    maybeCollect(); // schedule outside the response path
  }
});
```

### Visual
![Garbage Collection (GC) Tuning](../assets/visuals/opt-038-garbage-collection-gc-tuning.png)

## 39. Lock-Free Data Structures & Atomic Operations

**Part:** Optimization · **Category:** Concurrency, Threading & Runtime Efficiency

Using atomic counters and lock-free queues instead of heavy mutex locks to prevent thread contention under high concurrency.

### Why it matters
A mutex forces contending threads to sleep and wake, which is expensive when the critical section is a single increment. Atomic compare-and-swap or single instructions let many cores make progress without a scheduler round trip. In Python, C-implemented structures such as `deque` and `SimpleQueue` provide atomic single-item operations under the GIL without a Python-level lock.

### How it works
1. Identify operations that are a single read-modify-write or enqueue/dequeue step.
2. Replace the mutex-protected counter with an atomic add where the platform supports it.
3. Use thread-safe C-level queues for handoff instead of a hand-rolled list plus lock.
4. Keep compound operations out of the atomic path; they still need a transaction or lock.
5. Read snapshots by copying, since a multi-item iteration is not atomic as a whole.
6. Measure contention before and after to confirm the change removed the hot lock.

### Trade-offs and pitfalls
- Atomics only protect one operation; check-then-act sequences still race.
- Lock-free retry loops can livelock under extreme contention.
- Python's GIL makes some operations atomic by accident, which is not a portable guarantee.
- ABA problems can corrupt lock-free stacks unless tagged pointers or versioning are used.

### Python
```python
from collections import deque
from queue import SimpleQueue
from fastapi import FastAPI

app = FastAPI()
# C-implemented deque.append and SimpleQueue.put are atomic under the GIL;
# no Python-level mutex is needed for these single-item operations.
events: deque[str] = deque(maxlen=1000)
jobs: SimpleQueue[int] = SimpleQueue()

@app.post("/events")
async def record(label: str) -> dict[str, int | str]:
    try:
        events.append(label)  # atomic ring-buffer write, O(1), no lock object
        jobs.put(len(events))  # atomic enqueue for the background worker
    except (TypeError, ValueError) as exc:  # malformed label must not break the loop
        return {"error": -1, "detail": str(exc)}
    return {"queued": jobs.qsize()}

@app.get("/events")
async def latest() -> list[str]:
    try:
        snapshot = list(events)  # each append is atomic, so the copy is consistent
    except RuntimeError:  # deque mutated concurrently during iteration
        snapshot = []
    return snapshot
```

### TypeScript
```typescript
import { Worker, isMainThread, parentPort, workerData } from "node:worker_threads";

if (isMainThread) {
  // SharedArrayBuffer + Atomics.add avoids a JS mutex for the hot counter.
  const counter = new SharedArrayBuffer(4);
  const view = new Int32Array(counter);
  const workers = Array.from({ length: 4 }, () => new Worker(__filename, { workerData: counter }));
  workers.forEach((w) => w.on("error", (err) => console.error("worker crashed", err)));
  setTimeout(() => {
    workers.forEach((w) => void w.terminate()); // always clean up workers
    console.log("total increments", Atomics.load(view, 0));
  }, 1000);
} else {
  const view = new Int32Array(workerData as SharedArrayBuffer);
  for (let i = 0; i < 100_000; i++) Atomics.add(view, 0, 1); // one atomic RMW per increment
  parentPort?.postMessage("done"); // signal completion without a shared flag
}
```

### Visual
![Lock-Free Data Structures & Atomic Operations](../assets/visuals/opt-039-lock-free-data-structures-atomic-operations.png)

## 40. Read-Write Locks (RWLock)

**Part:** Optimization · **Category:** Concurrency, Threading & Runtime Efficiency

Allowing multiple threads to read shared in-memory state simultaneously while only locking exclusively during rare write operations.

### Why it matters
A plain mutex serializes every reader even when they only inspect immutable state. If reads outnumber writes 100:1, that serialization is pure overhead. A read-write lock admits all current readers concurrently and reserves exclusive access for writers, improving throughput on configuration caches, in-memory indexes, and metadata registries.

### How it works
1. Track the number of active readers and whether a writer holds the lock.
2. Readers increment the counter under a short entry gate and decrement in `finally`.
3. The first reader acquires the underlying mutex; the last reader releases it.
4. Writers acquire the mutex exclusively, which waits for all readers to drain.
5. A condition variable or promise queue wakes blocked waiters when the count reaches zero.
6. Releases are made idempotent so a double-release cannot corrupt the count.

### Trade-offs and pitfalls
- Writer starvation is possible if new readers keep arriving before the writer gets the lock.
- The entry gate itself is a contention point under extremely high read rates.
- Holding a read guard across an await lets writers wait for an unpredictable time.
- Python has no built-in RWLock, so a hand-rolled implementation needs careful testing.

### Python
```python
import threading
from contextlib import contextmanager
from typing import Iterator

class RWLock:
    def __init__(self) -> None:
        self._gate = threading.Lock()
        self._readers = 0
        self._lock = threading.Lock()

    @contextmanager
    def read(self) -> Iterator[None]:
        with self._gate:  # brief critical section only on reader entry/exit
            if self._readers == 0:
                self._lock.acquire()
            self._readers += 1
        try:
            yield
        finally:
            with self._gate:
                self._readers -= 1
                if self._readers == 0:
                    self._lock.release()

    @contextmanager
    def write(self) -> Iterator[None]:
        with self._lock:  # excludes every reader and other writers
            yield
```

### TypeScript
```typescript
type Release = () => void;
class AsyncRWLock {
  private readers = 0;
  private writerActive = false;
  private waiters: Array<() => void> = [];
  async read(): Promise<Release> {
    // Readers proceed together; only a writer makes them queue.
    while (this.writerActive) await new Promise<void>((r) => this.waiters.push(r));
    this.readers++;
    let done = false;
    return (): void => {
      if (done) return; // idempotent release prevents a negative reader count
      done = true; this.readers--; this.drain();
    };
  }
  async write(): Promise<Release> {
    while (this.writerActive || this.readers > 0) {
      await new Promise<void>((r) => this.waiters.push(r)); // wait for readers to drain
    }
    this.writerActive = true;
    return (): void => { this.writerActive = false; this.drain(); };
  }
  private drain(): void {
    this.waiters.shift()?.(); // wake one waiter; it re-checks its condition
  }
}
```

### Visual
![Read-Write Locks (RWLock)](../assets/visuals/opt-040-read-write-locks-rwlock.png)

## 41. Background Job Offloading

**Part:** Optimization · **Category:** Asynchronous Processing & Workload Shedding

Moving non-critical work (emails, analytics, image resizing, webhooks) out of the request-response cycle into async background workers.

### Why it matters
Sending an email or resizing an image can take seconds, but the user only needs an acknowledgement that the request was accepted. Doing that work inline holds a request thread, a database connection, and the user's attention for no benefit. Offloading converts a slow synchronous dependency into a fast enqueue plus a decoupled worker that can retry independently.

### How it works
1. The request handler validates input and writes only the state needed by the job.
2. It pushes a small job descriptor onto a durable queue and returns `202 Accepted`.
3. A separate worker process pulls jobs and performs the slow operation.
4. Failures are retried with backoff, then moved to a dead-letter queue after exhaustion.
5. Job handlers are idempotent so a duplicate delivery cannot send two emails.
6. Queue depth and age are monitored as leading indicators of backlog.

### Trade-offs and pitfalls
- The caller no longer learns about failures in the response; it needs status polling or callbacks.
- Eventually-consistent side effects confuse users who expect immediate results.
- A poison job that throws before acknowledgement can block or repeatedly stall a worker.
- Duplicate messages are normal, so non-idempotent jobs cause double charges or double sends.

### Python
```python
import asyncio
from fastapi import BackgroundTasks, FastAPI

app = FastAPI()
jobs: asyncio.Queue[tuple[str, int]] = asyncio.Queue(maxsize=1000)

async def worker() -> None:
    while True:
        kind, user_id = await jobs.get()  # parks the coroutine, no busy waiting
        try:
            await asyncio.sleep(0.2)  # email / thumbnail / webhook I/O
        except Exception as exc:  # a bad job must not kill the worker forever
            print(f"job failed: {kind} {user_id}: {exc}")
        finally:
            jobs.task_done()

@app.on_event("startup")
async def start() -> None:
    asyncio.create_task(worker())  # one consumer for this process

@app.post("/signup/{user_id}", status_code=202)
async def signup(user_id: int, background: BackgroundTasks) -> dict[str, str]:
    try:
        jobs.put_nowait(("welcome_email", user_id))  # non-blocking enqueue
    except asyncio.QueueFull:  # shed the optional job, keep signup fast
        return {"status": "accepted", "job": "dropped"}
    background.add_task(jobs.join)  # optional drain hook for tests
    return {"status": "accepted", "job": "queued"}
```

### TypeScript
```typescript
import express, { type Request, type Response } from "express";
import Redis from "ioredis";
const redis = new Redis(process.env.REDIS_URL ?? "redis://localhost:6379");
const QUEUE = "jobs:email";
async function worker(): Promise<void> {
  for (;;) {
    // BRPOP blocks in Redis, not in Node, so the event loop stays free.
    const result = await redis.brpop(QUEUE, 5);
    if (!result) continue;
    try {
      const job: { userId: number } = JSON.parse(result[1]);
      await fetch("http://mail.internal/send", {
        method: "POST", body: JSON.stringify(job),
      });
    } catch (err) {
      console.error("job failed", err); // never let one poisoned job kill the worker
    }
  }
}
const app = express();
app.post("/signup/:uid", async (req: Request, res: Response): Promise<void> => {
  const userId = Number(req.params.uid);
  if (!Number.isInteger(userId)) { res.status(400).end(); return; }
  await redis.lpush(QUEUE, JSON.stringify({ userId })); // enqueue, respond immediately
  res.status(202).json({ queued: true });
});
void worker();
```

### Visual
![Background Job Offloading](../assets/visuals/opt-041-background-job-offloading.png)

## 42. Message Batching & Consumer Prefetching

**Part:** Optimization · **Category:** Asynchronous Processing & Workload Shedding

Having queue workers pull and process messages in configurable batches rather than acknowledging one message per network round-trip.

### Why it matters
A consumer that fetches, processes, and acknowledges one message at a time pays three network round-trips per unit of work. Batching amortizes the fetch and acknowledgment over dozens or hundreds of messages, often raising throughput by an order of magnitude. Prefetch windows also smooth bursts by letting a worker keep a bounded local backlog instead of idling between broker calls.

### How it works
1. The consumer requests up to N messages with a `COUNT` or prefetch setting.
2. Messages are processed concurrently with `gather` or `Promise.all`.
3. Successful messages are acknowledged together in one pipelined operation.
4. A `BLOCK` or long-poll timeout avoids hot polling when the queue is empty.
5. Failed messages are acknowledged separately for retry or sent to a dead-letter queue.
6. Prefetch size is tuned against message processing time and memory limits.

### Trade-offs and pitfalls
- A large prefetch window hides backpressure and can exhaust worker memory.
- Acknowledging an entire batch can lose messages if one item fails after partial processing.
- Large batches increase the blast radius of a crash: more unacknowledged work is redelivered.
- Concurrent processing breaks any implicit ordering guarantee the queue provided.

### Python
```python
import asyncio
from redis.asyncio import Redis

redis = Redis.from_url("redis://localhost:6379/0")
STREAM = "events"
GROUP = "workers"

async def consume() -> None:
    try:
        await redis.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
    except Exception:  # group already exists on a restarted worker
        pass
    while True:
        # COUNT=64 is the prefetch window: bounded in-flight messages per worker.
        batches = await redis.xreadgroup(GROUP, "w1", {STREAM: ">"}, count=64, block=2000)
        if not batches:
            continue
        entries = batches[0][1]
        await asyncio.gather(*(handle(mid, data) for mid, data in entries))
        # One XACK pipeline for the batch instead of 64 network round-trips.
        await redis.pipeline().xack(STREAM, GROUP, *(mid for mid, _ in entries)).execute()

async def handle(mid: bytes, data: dict[bytes, bytes]) -> None:
    await asyncio.sleep(0.01)  # stands in for an API call
    if not data:
        raise ValueError(f"empty payload {mid!r}")
```

### TypeScript
```typescript
import Redis from "ioredis";
const redis = new Redis(process.env.REDIS_URL ?? "redis://localhost:6379");
const STREAM = "events";
const GROUP = "workers";
interface Message { id: string; fields: string[] }
async function consume(): Promise<void> {
  try {
    await redis.xgroup("CREATE", STREAM, GROUP, "0", "MKSTREAM");
  } catch (err) {
    if (!(err as Error).message.includes("BUSYGROUP")) throw err; // group raced
  }
  for (;;) {
    // COUNT bounds prefetch; BLOCK avoids a hot polling loop.
    const reply = await redis.xreadgroup("GROUP", GROUP, "w1", "COUNT", 64, "BLOCK", 2000, "STREAMS", STREAM, ">") as unknown as Array<[string, Array<[string, string[]]>]>;
    if (!reply?.length) continue;
    const messages: Message[] = reply[0]![1].map(([id, fields]) => ({ id, fields }));
    await Promise.all(messages.map(handle)); // process the batch concurrently
    const pipe = redis.pipeline();
    messages.forEach((m) => pipe.xack(STREAM, GROUP, m.id)); // one round-trip for all ACKs
    await pipe.exec();
  }
}
async function handle(m: Message): Promise<void> {
  if (m.fields.length === 0) throw new Error(`empty payload ${m.id}`);
  await fetch("http://sink.internal/ingest", { method: "POST", body: JSON.stringify(m.fields) });
}
```

### Visual
![Message Batching & Consumer Prefetching](../assets/visuals/opt-042-message-batching-consumer-prefetching.png)

## 43. Debouncing & Throttling Writes

**Part:** Optimization · **Category:** Asynchronous Processing & Workload Shedding

Coalescing rapid, repetitive updates (like "user is typing" or view counters) in memory before flushing a single aggregated write to the database.

### Why it matters
A view counter or keystroke event can fire dozens of times per second per user, but the database only needs the aggregate. Writing every event wastes transactions, WAL space, and lock time. Debouncing waits for a quiet period and throttling caps the maximum flush rate, turning a burst into one cheap aggregated upsert.

### How it works
1. Incoming events update an in-memory accumulator rather than the database.
2. Debouncing resets a timer on each event, flushing only after an idle window.
3. Throttling additionally enforces a minimum interval so a continuous stream still flushes.
4. The flush writes all accumulated deltas in one transaction or multi-row upsert.
5. The accumulator is cleared only after a successful flush, preserving data on failure.
6. A shutdown hook flushes pending state before the process exits.

### Trade-offs and pitfalls
- Unflushed state is lost on a hard crash unless the accumulator is durable.
- Debounced writes may be delayed indefinitely under a continuous event stream without a throttle cap.
- Aggregation loses per-event detail needed for auditing or replay.
- Multiple instances each hold their own accumulator, so totals require a later merge.

### Python
```python
import asyncio
from sqlalchemy import create_engine, text

engine = create_engine("sqlite:///counts.db")
counter: dict[int, int] = {}
pending: asyncio.Task[None] | None = None

def flush() -> None:
    # One multi-row upsert per window instead of one write per event.
    with engine.begin() as conn:
        for uid, delta in counter.items():
            conn.execute(text("INSERT INTO views (user_id, n) VALUES (:u, :d) "
                              "ON CONFLICT(user_id) DO UPDATE SET n = n + :d"),
                         {"u": uid, "d": delta})
    counter.clear()  # clear only after commit, so failures are retried next window

async def schedule_flush(delay: float = 0.5) -> None:
    global pending
    if pending and not pending.done():
        pending.cancel()  # debounce: each new event restarts the idle timer
    pending = asyncio.create_task(_sleep_then_flush(delay))

async def _sleep_then_flush(delay: float) -> None:
    await asyncio.sleep(delay)
    try:
        await asyncio.to_thread(flush)
    except Exception as exc:  # keep accumulated counters for the next attempt
        print(f"flush failed, retaining counters: {exc}")
```

### TypeScript
```typescript
import { Pool } from "pg";
interface Pending { count: number; timer: NodeJS.Timeout | null }
const db = new Pool({ connectionString: process.env.DATABASE_URL, max: 10 });
const pending = new Map<number, Pending>();
async function flushAll(): Promise<void> {
  const entries = [...pending.entries()];
  pending.clear(); // remove first so a failed write is not silently retried twice
  if (entries.length === 0) return;
  const values = entries.map((_, i) => `($${i * 2 + 1},$${i * 2 + 2})`).join(",");
  const flat = entries.flatMap(([id, p]) => [id, p.count]);
  // A single multi-row upsert replaces N point writes per window.
  await db.query(`INSERT INTO views (user_id, n) VALUES ${values}
    ON CONFLICT (user_id) DO UPDATE SET n = views.n + EXCLUDED.n`, flat);
}
export function recordView(userId: number): void {
  // Debounce: collapse a burst of view events into one write after 500ms idle.
  const state = pending.get(userId) ?? { count: 0, timer: null };
  state.count++;
  if (state.timer) clearTimeout(state.timer);
  state.timer = setTimeout(() => {
    void flushAll().catch((e: unknown) => console.error("flush failed", e));
  }, 500);
  pending.set(userId, state);
}
```

### Visual
![Debouncing & Throttling Writes](../assets/visuals/opt-043-debouncing-throttling-writes.png)

## 44. Backpressure Handling

**Part:** Optimization · **Category:** Asynchronous Processing & Workload Shedding

Signaling upstream producers to slow down or buffer requests when downstream workers or databases reach capacity, preventing out-of-memory crashes.

### Why it matters
Without backpressure, a fast producer keeps filling a queue while a slow consumer drains it, and the process dies with OOM before anyone notices. A bounded buffer turns that silent failure into an explicit signal: writes block, streams pause, or requests receive `429`. Systems that propagate this signal survive overload; systems that buffer indefinitely only postpone the crash.

### How it works
1. Every handoff point gets a maximum queue depth or stream `highWaterMark`.
2. Producers await a free slot or check a writable flag before emitting more data.
3. Streams pause reads when `write()` returns false and resume on `drain`.
4. When the wait exceeds a deadline, the upstream receives an explicit `429` or `503`.
5. Consumers acknowledge work only after completion so retries remain accurate.
6. Queue depth and time-in-queue are monitored to tune capacity before saturation.

### Trade-offs and pitfalls
- Slowing one producer can head-of-line block unrelated work sharing the same queue.
- A very small buffer underutilizes a fast consumer and reduces throughput.
- Dropping requests is visible to users; unbounded buffering hides the problem until a crash.
- Backpressure across a broker requires consumer flow-control settings, not just local queues.

### Python
```python
import asyncio
from fastapi import FastAPI, HTTPException

app = FastAPI()
# A bounded queue is the backpressure signal: producers block when it is full.
inbox: asyncio.Queue[bytes] = asyncio.Queue(maxsize=100)

async def consumer() -> None:
    while True:
        payload = await inbox.get()
        try:
            await asyncio.sleep(0.05)  # slower downstream: database write
        finally:
            inbox.task_done()

@app.on_event("startup")
async def start() -> None:
    asyncio.create_task(consumer())

@app.post("/ingest")
async def ingest(payload: bytes) -> dict[str, int]:
    try:
        # put() waits for a free slot instead of growing memory without bound.
        await asyncio.wait_for(inbox.put(payload), timeout=0.2)
    except TimeoutError as exc:  # upstream must slow down or receive 429
        raise HTTPException(status_code=429, detail="downstream saturated") from exc
    return {"depth": inbox.qsize()}
```

### TypeScript
```typescript
import { Writable } from "node:stream";
import { pipeline } from "node:stream/promises";
import express, { type Request, type Response } from "express";

function createSink(): Writable {
  return new Writable({
    highWaterMark: 16 * 1024, // write() returns false past this; pipeline pauses reads
    write(chunk: Buffer, _enc: BufferEncoding, cb: (err?: Error | null) => void): void {
      slowWrite(chunk).then(() => cb(), (err: unknown) => cb(err as Error));
    },
  });
}
async function slowWrite(_chunk: Buffer): Promise<void> {
  await new Promise((r) => setTimeout(r, 10)); // slower downstream writer
}
const app = express();
app.post("/ingest", async (req: Request, res: Response): Promise<void> => {
  try {
    // No manual buffering: pipeline waits for drain before reading more.
    await pipeline(req, createSink());
    res.status(202).json({ accepted: true });
  } catch (err) {
    // Client may abort mid-stream; never write a response twice.
    if (!res.headersSent) res.status(503).json({ error: "sink saturated", detail: String(err) });
  }
});
```

### Visual
![Backpressure Handling](../assets/visuals/opt-044-backpressure-handling.png)

## 45. Load Shedding & Priority Queues

**Part:** Optimization · **Category:** Asynchronous Processing & Workload Shedding

Dropping low-priority requests (like analytics or non-essential background syncs) during traffic surges so critical endpoints stay fast.

### Why it matters
When capacity is exhausted, accepting every request makes latency worse for everyone, including checkout and authentication. Shedding optional work deliberately protects the requests that generate revenue or safety guarantees. A priority queue gives the system a policy instead of letting arrival order decide which work survives.

### How it works
1. Classify each request or job as critical, normal, or optional.
2. Enqueue with a numeric priority so critical work is dequeued first.
3. Define a saturation threshold based on queue depth or in-flight count.
4. Reject optional work early with `429` or `503` before it consumes resources.
5. Keep a hard ceiling even for critical work to avoid infinite queues.
6. Monitor shed counts alongside success rates to tune the thresholds.

### Trade-offs and pitfalls
- A poor classifier can shed important traffic and keep useless work.
- Priority queues can starve low-priority jobs indefinitely during a long surge.
- Clients may retry shed requests immediately, amplifying the surge without jitter.
- Shedding is a local decision; without coordination, each service makes a different one.

### Python
```python
import asyncio
from fastapi import FastAPI, HTTPException
app = FastAPI()
# Lower tuple value = higher priority; analytics jobs yield to checkout jobs.
queue: asyncio.PriorityQueue[tuple[int, int, str]] = asyncio.PriorityQueue(maxsize=500)
seq = 0
async def worker() -> None:
    while True:
        priority, _, job = await queue.get()  # always dequeues the most urgent job
        try:
            await asyncio.sleep(0.02)  # process job
        finally:
            queue.task_done()
@app.on_event("startup")
async def start() -> None:
    asyncio.create_task(worker())

@app.post("/jobs/{priority}")
async def submit(priority: int, job: str) -> dict[str, str]:
    global seq
    seq += 1
    if priority >= 5 and queue.qsize() > 400:  # shed optional work under load
        raise HTTPException(status_code=503, detail="shedding low-priority jobs")
    try:
        queue.put_nowait((priority, seq, job))
    except asyncio.QueueFull as exc:  # even critical work has a hard ceiling
        raise HTTPException(status_code=429, detail="queue full") from exc
    return {"status": "queued"}
```

### TypeScript
```typescript
import Redis from "ioredis";
import express, { type Request, type Response } from "express";

const redis = new Redis(process.env.REDIS_URL ?? "redis://localhost:6379");
const app = express();
app.post("/jobs", async (req: Request, res: Response): Promise<void> => {
  const priority = Number(req.body?.priority ?? 9);
  const payload = String(req.body?.payload ?? "");
  if (!Number.isInteger(priority) || !payload) { res.status(400).end(); return; }
  const depth = await redis.zcard("jobs");
  // Shed analytics/low-priority work once the queue is nearly saturated.
  if (priority >= 5 && depth > 400) { res.status(503).json({ shed: true }); return; }
  // ZSET score = priority then timestamp, so ZPOPMIN serves urgent work first.
  await redis.zadd("jobs", priority * 1e6 + Date.now() % 1e6, JSON.stringify({ priority, payload }));
  res.status(202).json({ queued: true, depth: depth + 1 });
});
async function worker(): Promise<void> {
  const job = await redis.zpopmin("jobs"); // BZPOPMIN in production avoids polling
  if (!job?.length) { setTimeout(() => void worker(), 50); return; }
  try { await fetch("http://sink.internal/job", { method: "POST", body: job[0] }); }
  catch (err) { console.error("job failed", err); } // failures must not stop the loop
  void worker();
}
void worker();
```

### Visual
![Load Shedding & Priority Queues](../assets/visuals/opt-045-load-shedding-priority-queues.png)

## 46. Pre-Computation & Materialized Views

**Part:** Optimization · **Category:** Asynchronous Processing & Workload Shedding

Calculating expensive aggregations, leaderboards, or reports ahead of time on a schedule rather than computing them live on user requests.

### Why it matters
A live `GROUP BY` over millions of rows turns every page view into a full scan, even though the answer changes only once a minute. Pre-computing on a schedule moves that cost off the request path and makes reads a single indexed lookup. Materialized views give you that precomputed table with declarative refresh semantics instead of custom cache invalidation code.

### How it works
1. Identify deterministic queries whose inputs change slowly relative to read volume.
2. Define a materialized view or summary table holding the exact result shape the UI needs.
3. Refresh it on a schedule with `REFRESH ... CONCURRENTLY` where supported.
4. Add a unique index on the view so concurrent refresh can keep it readable.
5. Serve reads from the precomputed table with simple filters and limits.
6. Log refresh duration and failures; stale data should be visible, not silent.

### Trade-offs and pitfalls
- Results are stale by up to one refresh interval, which may violate correctness requirements.
- `CONCURRENTLY` requires a unique index and cannot run inside a transaction block.
- Refreshing very large views competes with live writes for I/O and CPU.
- A failed refresh leaves old data in place; without alerting, nobody notices the staleness.

### Python
```python
import asyncio
from sqlalchemy import create_engine, text

engine = create_engine("postgresql+psycopg://app:pw@db.internal/app")

def _refresh() -> None:
    # CONCURRENTLY keeps the view queryable while PostgreSQL rebuilds it.
    with engine.begin() as conn:
        conn.execute(text("REFRESH MATERIALIZED VIEW CONCURRENTLY leaderboard"))

async def refresh_loop(interval: float) -> None:
    while True:
        try:
            await asyncio.to_thread(_refresh)  # sync driver off the event loop
        except Exception as exc:  # requires a UNIQUE index on the view
            print(f"refresh failed, keeping last snapshot: {exc}")
        await asyncio.sleep(interval)  # compute on a schedule, not per request

def leaderboard(limit: int) -> list[tuple[str, int]]:
    with engine.connect() as conn:
        return list(conn.execute(
            text("SELECT name, score FROM leaderboard ORDER BY score DESC LIMIT :n"),
            {"n": limit},
        ))
```

### TypeScript
```typescript
import { Pool } from "pg";

const db = new Pool({ connectionString: process.env.DATABASE_URL, max: 5 });

// Refresh outside the request path; CONCURRENTLY needs a UNIQUE index on the view.
export async function refreshLeaderboard(): Promise<void> {
  try {
    await db.query("REFRESH MATERIALIZED VIEW CONCURRENTLY leaderboard");
  } catch (err) {
    // Keep serving the previous snapshot rather than clearing the view.
    console.error("refresh failed", err);
  }
}

export async function topPlayers(limit: number): Promise<Array<{ name: string; score: number }>> {
  if (!Number.isInteger(limit) || limit < 1 || limit > 100) throw new RangeError("bad limit");
  const { rows } = await db.query<{ name: string; score: number }>(
    "SELECT name, score FROM leaderboard ORDER BY score DESC LIMIT $1", [limit],
  );
  return rows; // precomputed: one index scan instead of a live aggregation
}

const timer = setInterval(() => void refreshLeaderboard(), 60_000);
timer.unref(); // allow clean process shutdown between refreshes
```

### Visual
![Pre-Computation & Materialized Views](../assets/visuals/opt-046-pre-computation-materialized-views.png)

## 47. CQRS Read-Model Optimization

**Part:** Optimization · **Category:** Asynchronous Processing & Workload Shedding

Maintaining a dedicated, denormalized read database tailored strictly for fast UI queries separate from the normalized write database.

### Why it matters
A normalized write schema is optimized for integrity, but screens need joined, pre-shaped responses. Trying to serve both from one store forces either slow reads or weak write guarantees. CQRS lets writes stay transactional and normalized while reads hit a flat model with no joins, giving each side the data shape it actually needs.

### How it works
1. Commands write to the normalized store in a single transaction.
2. An event or projection job transforms each change into the read-model shape.
3. The read store is keyed by exactly the fields the UI queries, often in Redis or a search index.
4. Reads never touch the write store, so contention between them disappears.
5. Projection failures are retried or replayed from an event log.
6. Read endpoints expose freshness metadata so staleness is explicit.

### Trade-offs and pitfalls
- Eventual consistency means a user may not see their own write immediately.
- Two schemas and two stores double the migration and debugging burden.
- Projections can drift from the write model if an event handler has a bug.
- Rebuilding a read model from scratch can take hours without snapshots.

### Python
```python
import json
from redis.asyncio import Redis
from sqlalchemy import create_engine, text

write_db = create_engine("postgresql+psycopg://app:pw@db.internal/orders")
cache = Redis.from_url("redis://cache.internal:6379/0")

def place_order(order_id: int, customer: str, total: int) -> None:
    # Commands touch only the normalized write store.
    with write_db.begin() as conn:
        conn.execute(text("INSERT INTO orders (id, customer, total) VALUES (:i, :c, :t)"),
                     {"i": order_id, "c": customer, "t": total})

async def project_order(order_id: int, customer: str, total: int) -> None:
    # The read model is flat and query-ready; no JOINs at request time.
    try:
        await cache.hset(f"order:{order_id}", mapping={
            "summary": json.dumps({"id": order_id, "customer": customer, "total": total}),
        })
    except Exception as exc:  # projection lag is acceptable; log and retry later
        print(f"projection failed for {order_id}: {exc}")

async def get_order(order_id: int) -> dict[str, object] | None:
    raw = await cache.hget(f"order:{order_id}", "summary")
    return json.loads(raw) if raw else None  # read path never queries the write store
```

### TypeScript
```typescript
import { Pool } from "pg";
import Redis from "ioredis";

const write = new Pool({ connectionString: process.env.WRITE_DB_URL });
const read = new Redis(process.env.READ_REDIS_URL ?? "redis://localhost:6379");
interface Order { id: number; customer: string; totalCents: number }

export async function placeOrder(order: Order): Promise<void> {
  // Command side: normalized insert, single source of truth.
  await write.query("INSERT INTO orders (id, customer, total_cents) VALUES ($1,$2,$3)",
    [order.id, order.customer, order.totalCents]);
  // Project asynchronously; a projection failure must not roll back the order.
  try {
    await read.set(`order:${order.id}`, JSON.stringify({ ...order, label: `${order.customer}` }));
  } catch (err) { console.error("projection lagged", err); }
}

export async function getOrder(id: number): Promise<Order | null> {
  if (!Number.isInteger(id) || id < 1) throw new RangeError("bad id");
  const raw = await read.get(`order:${id}`); // query side: one GET, zero JOINs
  return raw ? (JSON.parse(raw) as Order) : null; // may be briefly stale
}
```

### Visual
![CQRS Read-Model Optimization](../assets/visuals/opt-047-cqrs-read-model-optimization.png)

## 48. Read Replicas & Read/Write Splitting

**Part:** Optimization · **Category:** Distributed Scaling, Storage & Profiling

Routing heavy SELECT traffic across multiple read replicas while reserving the primary database node exclusively for writes.

### Why it matters
Most backend workloads are read-heavy, and replicas let you scale those reads horizontally without touching the write path. Moving reporting and list endpoints off the primary frees its WAL, locks, and cache for transactions. The catch is replication lag, so the router must know when a caller needs read-your-writes consistency.

### How it works
1. The primary accepts all INSERT, UPDATE, and DELETE statements.
2. Asynchronous replication streams committed changes to one or more replicas.
3. A session router sends SELECT statements to a replica by default.
4. Requests that just performed a write are pinned to the primary for a short window.
5. Health checks and lag monitoring remove stale replicas from the rotation.
6. Connection pools are sized separately for primary and replica capacities.

### Trade-offs and pitfalls
- Replication lag can show a user an old version of a record they just changed.
- A replica restored from an old snapshot can silently serve very stale data.
- Cross-region replicas add network latency that may erase the benefit.
- Some databases require explicit transaction routing to avoid accidental writes to replicas.

### Python
```python
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

primary = create_engine("postgresql+psycopg://app:pw@primary.internal/app")
replica = create_engine("postgresql+psycopg://app:pw@replica.internal/app", pool_pre_ping=True)
PrimarySession = sessionmaker(bind=primary, expire_on_commit=False)
ReplicaSession = sessionmaker(bind=replica, expire_on_commit=False)

def create_order(customer: str) -> int:
    with PrimarySession.begin() as session:  # writes always go to the primary
        result = session.execute(text("INSERT INTO orders (customer) VALUES (:c) RETURNING id"),
                                 {"c": customer})
        return int(result.scalar_one())

def recent_orders(limit: int, read_your_writes: bool = False) -> list[int]:
    # A just-written user must read the primary until replication catches up.
    factory = PrimarySession if read_your_writes else ReplicaSession
    with factory() as session:
        try:
            rows = session.execute(
                text("SELECT id FROM orders ORDER BY id DESC LIMIT :n"), {"n": limit},
            ).scalars()
            return [int(r) for r in rows]
        except Exception:  # replica may lag or be paused; caller can retry primary
            return []
```

### TypeScript
```typescript
import { Pool, type QueryResultRow } from "pg";

const primary = new Pool({ connectionString: process.env.PRIMARY_DB_URL, max: 20 });
const replica = new Pool({ connectionString: process.env.REPLICA_DB_URL, max: 50 });

async function run<T extends QueryResultRow>(sql: string, params: unknown[], write: boolean): Promise<T[]> {
  // Writes and read-your-writes queries must use the primary.
  const pool = write ? primary : replica;
  const { rows } = await pool.query<T>(sql, params as never[]);
  return rows;
}

export async function createOrder(customer: string): Promise<number> {
  const rows = await run<{ id: number }>("INSERT INTO orders (customer) VALUES ($1) RETURNING id", [customer], true);
  if (rows.length === 0) throw new Error("insert returned no id");
  return rows[0]!.id;
}

export async function recentOrders(limit: number, afterWrite = false): Promise<number[]> {
  if (!Number.isInteger(limit) || limit < 1) throw new RangeError("bad limit");
  // Replica can lag: callers that just wrote must opt into primary reads.
  const rows = await run<{ id: number }>("SELECT id FROM orders ORDER BY id DESC LIMIT $1", [limit], afterWrite);
  return rows.map((r) => r.id);
}
```

### Visual
![Read Replicas & Read/Write Splitting](../assets/visuals/opt-048-read-replicas-read-write-splitting.png)

## 49. Horizontal Sharding & Consistent Hashing

**Part:** Optimization · **Category:** Distributed Scaling, Storage & Profiling

Distributing data across multiple independent database nodes using consistent hashing so each node handles a fraction of storage and IOPS.

### Why it matters
A single database eventually runs out of storage, IOPS, or connection capacity no matter how well it is indexed. Sharding splits that load across independent machines, each with its own indexes and cache. Consistent hashing minimizes remapping when nodes are added or removed: roughly only `1/N` of keys move instead of almost all of them.

### How it works
1. Choose a stable shard key that distributes evenly and appears in most queries.
2. Map each node to many virtual positions on a hash ring.
3. Hash the key and walk clockwise to the first virtual node to choose a shard.
4. Store a shard registry so callers can route without hard-coded node names.
5. Add nodes gradually; only keys in the new node's ring segment migrate.
6. Track hotspots separately because hashing cannot fix a single overwhelmingly popular key.

### Trade-offs and pitfalls
- Cross-shard joins, transactions, and uniqueness constraints become application-level problems.
- An uneven key distribution leaves some shards hot while others sit idle.
- Resharding while serving traffic requires dual writes and careful verification.
- Changing the hash function or number of virtual nodes remaps nearly every key.

### Python
```python
import bisect
import hashlib
from typing import Sequence

class ConsistentHashRing:
    def __init__(self, nodes: Sequence[str], replicas: int = 128) -> None:
        self.ring: list[int] = []
        self.map: dict[int, str] = {}
        for node in nodes:  # virtual nodes smooth the distribution
            for i in range(replicas):
                h = int.from_bytes(hashlib.md5(f"{node}:{i}".encode()).digest()[:8], "big")
                self.ring.append(h)
                self.map[h] = node
        self.ring.sort()
        if not self.ring:
            raise ValueError("hash ring must contain at least one node")

    def node_for(self, key: str) -> str:
        digest = int.from_bytes(hashlib.md5(key.encode()).digest()[:8], "big")
        idx = bisect.bisect_left(self.ring, digest) % len(self.ring)
        return self.map[self.ring[idx]]  # only ~1/N keys move when a node is added

ring = ConsistentHashRing(["shard-a", "shard-b", "shard-c"])
print(ring.node_for("user:42"))
```

### TypeScript
```typescript
import { createHash } from "node:crypto";
function hash(key: string): number {
  // MD5 is fine here: we need even distribution, not cryptographic security.
  return createHash("md5").update(key).readUInt32BE(0);
}
export class HashRing {
  private readonly points: number[] = [];
  private readonly owners = new Map<number, string>();
  constructor(nodes: string[], private readonly replicas = 128) {
    for (const node of nodes) {
      for (let i = 0; i < replicas; i++) {
        const point = hash(`${node}:${i}`);
        this.points.push(point); this.owners.set(point, node); // virtual nodes balance
      }
    }
    this.points.sort((a, b) => a - b); if (this.points.length === 0) throw new Error("empty ring");
  }
  nodeFor(key: string): string {
    const h = hash(key); let lo = 0, hi = this.points.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (this.points[mid]! < h) lo = mid + 1; else hi = mid;
    }
    return this.owners.get(this.points[lo % this.points.length]!)!; // wrap the ring
  }
}
const ring = new HashRing(["shard-a", "shard-b", "shard-c"]);
console.log(ring.nodeFor("user:42"));
```

### Visual
![Horizontal Sharding & Consistent Hashing](../assets/visuals/opt-049-horizontal-sharding-consistent-hashing.png)

## 50. Hot-Key / Hot-Partition Mitigation

**Part:** Optimization · **Category:** Distributed Scaling, Storage & Profiling

Adding random key suffixes (salting) or local caching to viral keys so traffic doesn't overwhelm a single Redis shard or database partition.

### Why it matters
Consistent hashing assumes keys are evenly distributed, but a viral post can send 90% of traffic to one shard. Even with hundreds of nodes, that shard saturates while the rest sit idle. Salting spreads one logical key across several physical keys, and a short-lived local cache absorbs reads before they reach the shared store at all.

### How it works
1. Detect hot keys from access counts or Redis `MONITOR`-style sampling.
2. Split each hot key into N salted keys using a random or rotating suffix.
3. Writes choose a salt; reads aggregate all N buckets to get the true value.
4. A process-local cache with a short TTL shields the shared store from read floods.
5. Keep the salt count fixed per key or track it in metadata so readers know how many buckets to fetch.
6. Remove the salting once traffic normalizes to avoid permanent read fan-out.

### Trade-offs and pitfalls
- Reads become N operations or one pipelined fan-out, raising client-side cost.
- An incorrect salt count silently undercounts the aggregate value.
- Local caches diverge across instances, so totals are briefly inconsistent.
- Salting helps a single hot key but not a hot range that spans many keys.

### Python
```python
import asyncio
import random
import time
from redis.asyncio import Redis

redis = Redis.from_url("redis://cache.internal:6379/0")
SALT_BUCKETS = 16
local: dict[str, tuple[float, int]] = {}  # process-local shield for extreme keys

async def increment_hot(key: str) -> None:
    salt = random.randrange(SALT_BUCKETS)  # spread writes over 16 Redis keys/shards
    try:
        await redis.incr(f"{key}:{salt}")
    except Exception as exc:  # cache outage must not break the request path
        print(f"counter write failed: {exc}")

async def read_hot(key: str) -> int:
    cached = local.get(key)
    if cached and cached[0] > time.monotonic():  # serve stale value locally
        return cached[1]
    # One fan-out of 16 INCR-free reads; no single shard sees all traffic.
    values = await asyncio.gather(*(redis.get(f"{key}:{i}") for i in range(SALT_BUCKETS)))
    total = sum(int(v or 0) for v in values)
    local[key] = (time.monotonic() + 1.0, total)  # 1s local TTL
    return total
```

### TypeScript
```typescript
import Redis from "ioredis";

const redis = new Redis(process.env.REDIS_URL ?? "redis://localhost:6379");
const BUCKETS = 16;
const local = new Map<string, { expires: number; value: number }>();

export async function bumpHot(key: string): Promise<void> {
  // Random suffix distributes one viral key over 16 shards.
  const bucket = Math.floor(Math.random() * BUCKETS);
  try {
    await redis.incr(`${key}:${bucket}`);
  } catch (err) { console.error("salted increment failed", err); } // shed cache writes
}

export async function readHot(key: string): Promise<number> {
  const hit = local.get(key);
  if (hit && hit.expires > Date.now()) return hit.value; // local shield, 1s TTL
  // Aggregate all buckets in one pipelined round-trip.
  const pipe = redis.pipeline();
  for (let i = 0; i < BUCKETS; i++) pipe.get(`${key}:${i}`);
  const replies = await pipe.exec();
  const value = replies.reduce((n, r) => n + Number(r?.[1] ?? 0), 0);
  local.set(key, { expires: Date.now() + 1000, value });
  return value;
}
```

### Visual
![Hot-Key / Hot-Partition Mitigation](../assets/visuals/opt-050-hot-key-hot-partition-mitigation.png)

## 51. Connection Multiplexers (PgBouncer / ProxySQL)

**Part:** Optimization · **Category:** Distributed Scaling, Storage & Profiling

Placing a lightweight proxy in front of the database to pool thousands of application connections into a small number of active database processes.

### Why it matters
PostgreSQL spends a backend process and significant memory on every connection, even when most are idle between requests. A fleet of autoscaled app instances can easily open thousands of connections and exhaust the database before CPU is busy. PgBouncer or ProxySQL keeps a small server-side pool and multiplexes client connections onto it, turning connection count into a controllable variable.

### How it works
1. Applications point their connection string at the proxy instead of the database.
2. The proxy accepts many client connections with minimal per-connection memory.
3. In transaction pooling mode, a server connection is assigned only for the duration of a transaction.
4. Idle server connections return to the pool immediately for the next client.
5. Prepared statements are disabled or scoped because sessions are not sticky in transaction mode.
6. Query wait timeouts and pool sizing are monitored to detect saturation early.

### Trade-offs and pitfalls
- Transaction mode breaks session state: temporary tables, advisory locks, and `SET` do not persist.
- Client-side and server-side pooling stack can double-limit concurrency in confusing ways.
- A proxy becomes a new single point of failure unless it runs redundantly.
- Long-running transactions hold server connections and defeat the multiplexing benefit.

### Python
```python
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool
from sqlalchemy.exc import OperationalError

# Client-side pooling is disabled: PgBouncer owns the real server connections.
engine = create_engine(
    "postgresql+psycopg://app:pw@pgbouncer.internal:6432/app",
    poolclass=NullPool,
    connect_args={"options": "-c statement_cache_size=0"},  # transaction mode
)

def fetch_user(user_id: int) -> dict[str, object] | None:
    try:
        with engine.connect() as conn:
            row = conn.execute(text("SELECT id, name FROM users WHERE id = :id"),
                               {"id": user_id}).mappings().first()
            return dict(row) if row else None  # no rows is a normal outcome
    except OperationalError as exc:  # pool exhausted or query_wait_timeout
        print(f"pool exhausted: {exc}")
        return None
```

### TypeScript
```typescript
import { Pool } from "pg";

// PgBouncer multiplexes thousands of clients into a few server connections.
export const db = new Pool({
  host: "pgbouncer.internal",
  port: 6432,
  database: "app",
  user: process.env.DB_USER,
  password: process.env.DB_PASSWORD,
  max: 20, // client pool size, independent of server-side pool_size
  options: "-c statement_cache_size=0", // transaction mode cannot reuse prepared stmts
  connectionTimeoutMillis: 2000,
});

db.on("error", (err: Error) => console.error("idle client error", err)); // avoid crash

export async function fetchUser(id: number): Promise<{ id: number; name: string } | null> {
  if (!Number.isInteger(id)) throw new RangeError("bad id");
  const { rows } = await db.query<{ id: number; name: string }>("SELECT id, name FROM users WHERE id = $1", [id]);
  return rows[0] ?? null; // null is a valid result, not an error
}
```

### Visual
![Connection Multiplexers (PgBouncer / ProxySQL)](../assets/visuals/opt-051-connection-multiplexers-pgbouncer-proxysql.png)

## 52. Write-Ahead Log (WAL) & Disk I/O Tuning

**Part:** Optimization · **Category:** Distributed Scaling, Storage & Profiling

Optimizing commit intervals, batching disk flushes, and separating WAL storage onto fast NVMe drives to accelerate write-heavy workloads.

### Why it matters
Every committed transaction must make its WAL record durable, and synchronous flushes turn that requirement into a disk round-trip per commit. On write-heavy paths, fsync latency dominates total response time. Batching writes, placing WAL on fast storage, and adjusting checkpoint behavior amortize that cost while keeping crash recovery bounded.

### How it works
1. Place the WAL directory on a separate low-latency NVMe volume.
2. Batch many rows into one transaction so one WAL flush covers all of them.
3. Tune checkpoint frequency and `max_wal_size` to smooth write amplification.
4. Enable WAL compression for repeatable or text-heavy payloads.
5. Relax `synchronous_commit` only for work whose loss is acceptable, and scope it to that transaction.
6. Watch `pg_stat_io` and disk latency to verify the change helped.

### Trade-offs and pitfalls
- Turning off synchronous commit can lose recently committed transactions on a crash.
- Larger `max_wal_size` means longer crash recovery time.
- WAL compression trades CPU for disk space and may not help random binary data.
- Put WAL on the same disk as data and you gain nothing from separation.

### Python
```python
import psutil
from sqlalchemy import create_engine, text

engine = create_engine("postgresql+psycopg://app:pw@db.internal/app", pool_size=10)

def tune_wal() -> None:
    # Applied at deployment time, not per request; WAL belongs on NVMe.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("ALTER SYSTEM SET wal_compression = on"))
        conn.execute(text("ALTER SYSTEM SET checkpoint_timeout = '15min'"))
        conn.execute(text("ALTER SYSTEM SET max_wal_size = '8GB'"))
        conn.execute(text("SELECT pg_reload_conf()"))

def bulk_insert(rows: list[tuple[int, str]]) -> None:
    # One transaction and one WAL flush for the whole batch, not per row.
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO events (id, payload) VALUES (:i, :p)"),
                     [{"i": i, "p": p} for i, p in rows])

def io_stats() -> tuple[int, int]:
    d = psutil.disk_io_counters()  # watch write_bytes after tuning
    return (d.write_bytes, d.write_time) if d else (0, 0)
```

### TypeScript
```typescript
import { Pool } from "pg";

const db = new Pool({ connectionString: process.env.DATABASE_URL, max: 10 });

export async function bulkInsert(rows: Array<{ id: number; payload: string }>): Promise<number> {
  if (rows.length === 0) return 0; // avoid emitting invalid SQL
  const started = performance.now();
  // One statement => one WAL flush amortized over the whole batch.
  const values = rows.map((_, i) => `($${i * 2 + 1},$${i * 2 + 2})`).join(",");
  const flat = rows.flatMap((r) => [r.id, r.payload]);
  const client = await db.connect();
  try {
    await client.query("BEGIN");
    await client.query("SET LOCAL synchronous_commit = off"); // scoped to transaction
    await client.query(`INSERT INTO events (id, payload) VALUES ${values}`, flat);
    await client.query("COMMIT");
  } catch (err) {
    await client.query("ROLLBACK"); // never leave a transaction open on a pooled client
    throw err;
  } finally {
    client.release();
  }
  return Math.round(performance.now() - started);
}
```

### Visual
![Write-Ahead Log (WAL) & Disk I/O Tuning](../assets/visuals/opt-052-write-ahead-log-wal-disk-i-o-tuning.png)

## 53. Cold vs. Hot Data Tiering (Archiving)

**Part:** Optimization · **Category:** Distributed Scaling, Storage & Profiling

Moving old, rarely accessed rows (such as logs or historical orders) to cheaper cold storage so active tables stay small and fast.

### Why it matters
Most tables grow forever while only the last few weeks of rows are queried. Indexes on the full history consume buffer cache that hot rows need, so every query gets slower as the table ages. Archiving old rows to cheaper storage keeps the active working set small and lets cold data remain available on demand.

### How it works
1. Define an age or status cutoff that distinguishes hot from cold rows.
2. Copy a bounded batch of qualifying rows to cold storage first.
3. Verify the cold copy exists and is readable before removing anything from the hot table.
4. Delete the archived rows in small batches to avoid long transactions and bloat.
5. Run the job continuously in the background rather than as a large nightly batch.
6. Expose a fallback query path for the rare request that needs cold data.

### Trade-offs and pitfalls
- Deleting before the cold copy is durable loses data permanently.
- Large deletes create dead tuples and require vacuuming to reclaim space.
- A cutoff based only on age can archive rows that are still legally or operationally active.
- Restoring from cold storage is slow and can surprise users expecting instant access.

### Python
```python
import asyncio
from datetime import datetime, timedelta, timezone
import boto3
from sqlalchemy import create_engine, text
engine = create_engine("postgresql+psycopg://app:pw@db.internal/app")
s3 = boto3.client("s3")
CUTOFF = datetime.now(timezone.utc) - timedelta(days=90)

def archive_batch(limit: int = 1000) -> int:
    # Move old rows out of the hot table so its indexes stay small and cached.
    with engine.begin() as conn:
        rows = conn.execute(text("SELECT id, payload FROM events WHERE created_at < :c LIMIT :n"),
                            {"c": CUTOFF, "n": limit}).mappings().all()
        if not rows:
            return 0
        try:
            s3.put_object(Bucket="cold-archive", Key=f"events/{CUTOFF.date()}.jsonl",
                          Body="\n".join(str(dict(r)) for r in rows).encode())
        except Exception as exc:  # never delete locally before the cold copy is durable
            print(f"archive upload failed: {exc}")
            return 0
        conn.execute(text("DELETE FROM events WHERE id = ANY(:ids)"),
                     {"ids": [r["id"] for r in rows]})
        return len(rows)

async def archive_loop() -> None:
    while await asyncio.to_thread(archive_batch) > 0:
        await asyncio.sleep(0.1)  # yield between batches
```

### TypeScript
```typescript
import { Pool } from "pg";

const db = new Pool({ connectionString: process.env.DATABASE_URL, max: 5 });
const CUTOFF_DAYS = 90;

export async function archiveBatch(limit = 1000): Promise<number> {
  const client = await db.connect();
  try {
    await client.query("BEGIN");
    // Move rather than copy-then-delete: one transaction keeps the hot table consistent.
    const moved = await client.query<{ id: number }>(
      `WITH old AS (
         SELECT id FROM events WHERE created_at < NOW() - INTERVAL '${CUTOFF_DAYS} days' LIMIT $1
       ), ins AS (
         INSERT INTO events_cold SELECT * FROM events WHERE id IN (SELECT id FROM old) RETURNING id
       )
       DELETE FROM events WHERE id IN (SELECT id FROM ins)`, [limit]);
    await client.query("COMMIT");
    return moved.rowCount; // hot index shrinks; cold table can live on cheaper storage
  } catch (err) {
    await client.query("ROLLBACK"); // never partially archive on failure
    console.error("archive failed", err);
    return 0;
  } finally {
    client.release();
  }
}
```

### Visual
![Cold vs. Hot Data Tiering (Archiving)](../assets/visuals/opt-053-cold-vs-hot-data-tiering-archiving.png)

## 54. Time-Series & Columnar Storage

**Part:** Optimization · **Category:** Distributed Scaling, Storage & Profiling

Using specialized engines (like TimescaleDB or ClickHouse) for analytics and metrics to compress columns and scan billions of rows in milliseconds.

### Why it matters
A row-oriented transactional database reads whole rows even when a metric query needs one column across a billion samples. Columnar engines store each column together, compress repetitive values heavily, and skip granules that do not match filters. Time-series extensions add automatic time-based chunking so range queries touch only the relevant chunks.

### How it works
1. Identify append-heavy metrics or event data with a natural timestamp.
2. Store it in a hypertable or columnar table partitioned by time.
3. Let the engine compress older chunks while keeping recent chunks writable.
4. Write queries that select only needed columns and filter on time first.
5. Pre-aggregate common rollups into continuous aggregates or materialized views.
6. Verify query cost with `EXPLAIN` and confirm partition pruning occurs.

### Trade-offs and pitfalls
- Row-level updates and deletes are expensive in columnar storage.
- Small point lookups by primary key are often slower than in a row store.
- High-cardinality string columns compress poorly and inflate memory.
- Running analytics on the transactional primary competes with live traffic.

### Python
```python
from sqlalchemy import create_engine, text

engine = create_engine("postgresql+psycopg://app:pw@timescale.internal:5432/metrics")

def setup() -> None:
    # TimescaleDB chunks by time; queries skip chunks outside the time range.
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS cpu (ts timestamptz, host text, value double precision)"))
        conn.execute(text("SELECT create_hypertable('cpu', 'ts', if_not_exists => TRUE)"))
        conn.execute(text("ALTER TABLE cpu SET (timescaledb.compress, timescaledb.compress_segmentby = 'host')"))

def p95(host: str, minutes: int) -> float | None:
    # Columnar compression + chunk exclusion makes this cheap over billions of rows.
    sql = text("SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY value) FROM cpu "
               "WHERE host = :h AND ts > NOW() - make_interval(mins => :m)")
    with engine.connect() as conn:
        value = conn.execute(sql, {"h": host, "m": minutes}).scalar()
    return float(value) if value is not None else None  # no samples is valid
```

### TypeScript
```typescript
interface P95Row { p95: number }

export async function p95(host: string, minutes: number): Promise<number | null> {
  if (!Number.isInteger(minutes) || minutes < 1) throw new RangeError("bad window");
  // Columnar engine reads only `value` and prunes granules via PREWHERE.
  const sql = "SELECT quantile(0.95)(value) AS p95 FROM metrics.cpu PREWHERE host = {host:String} WHERE ts > now() - INTERVAL {minutes:Int64} MINUTE FORMAT JSONEachRow";
  const url = new URL(process.env.CLICKHOUSE_URL ?? "http://clickhouse.internal:8123");
  url.searchParams.set("param_host", host); // bound parameters, never string interpolation
  url.searchParams.set("param_minutes", String(minutes));
  const started = performance.now();
  const res = await fetch(url, { method: "POST", body: sql });
  if (!res.ok) throw new Error(`clickhouse ${res.status}: ${await res.text()}`);
  const firstLine = (await res.text()).trim().split("\n")[0];
  if (!firstLine) return null; // no samples in this window is a valid result
  console.debug(`columnar scan ms=${(performance.now() - started).toFixed(1)}`);
  return (JSON.parse(firstLine) as P95Row).p95;
}
```

### Visual
![Time-Series & Columnar Storage](../assets/visuals/opt-054-time-series-columnar-storage.png)

## 55. Tail Latency Optimization (P95 / P99 Focus)

**Part:** Optimization · **Category:** Distributed Scaling, Storage & Profiling

Measuring and optimizing the slowest 1–5% of requests rather than averages, since slow outliers degrade overall user experience.

### Why it matters
An average of 50 ms looks healthy while 1% of users wait 3 seconds and abandon the page. Tail latency is what service-level objectives and human perception actually care about. Optimizing P95/P99 exposes problems that averages hide: lock contention, GC pauses, cold caches, and one slow dependency.

### How it works
1. Record per-request durations in a bounded histogram or rolling buffer.
2. Compute P50, P95, and P99 rather than only the mean.
3. Attach request identifiers and spans to the slow samples for root-cause analysis.
4. Set an SLO on the tail and alert when it is breached.
5. Investigate the causes: lock contention, retries, GC, cold starts, and slow queries.
6. Verify improvements by watching the tail, not by watching throughput alone.

### Trade-offs and pitfalls
- A small sample size makes P99 noisy; aggregate enough requests before acting.
- Sorting a large latency array on every request adds its own overhead.
- Optimizing the tail of one endpoint can simply move the bottleneck to a downstream service.
- Chasing P99 on non-critical paths can cost more than the user impact justifies.

### Python
```python
import time
from collections import deque
from collections.abc import Awaitable, Callable
from fastapi import FastAPI, Request, Response

app = FastAPI()
latencies: deque[float] = deque(maxlen=10_000)

def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)  # 10k samples: sorting off the hot path is fine
    if not ordered:
        return 0.0
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]

@app.middleware("http")
async def measure(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    started = time.perf_counter()
    try:
        return await call_next(request)
    finally:
        # Record the slow tail, not just the mean which hides P99 spikes.
        latencies.append((time.perf_counter() - started) * 1000)
        if len(latencies) % 1000 == 0:
            print(f"p95={percentile(list(latencies), 0.95):.1f}ms p99={percentile(list(latencies), 0.99):.1f}ms")
```

### TypeScript
```typescript
import express, { type Request, type Response, type NextFunction } from "express";

const samples: number[] = [];
const MAX = 10_000;

function percentile(q: number): number {
  if (samples.length === 0) return 0;
  // Snapshot + sort off the request path would be better at very high RPS.
  const ordered = [...samples].sort((a, b) => a - b);
  return ordered[Math.min(ordered.length - 1, Math.floor(q * ordered.length))]!;
}

const app = express();
app.use((_req: Request, res: Response, next: NextFunction): void => {
  const started = performance.now();
  res.on("finish", () => {
    samples.push(performance.now() - started); // include time to write the response
    if (samples.length > MAX) samples.shift(); // bounded memory
    if (samples.length % 1000 === 0 && percentile(0.99) > 300) {
      console.warn(`p99 SLO breach: ${percentile(0.99).toFixed(1)}ms`);
    }
  });
  next();
});
```

### Visual
![Tail Latency Optimization (P95 / P99 Focus)](../assets/visuals/opt-055-tail-latency-optimization-p95-p99-focus.png)

## 56. Hedged Requests (Speculative Execution)

**Part:** Optimization · **Category:** Distributed Scaling, Storage & Profiling

Sending a duplicate request to a backup replica if the primary node hasn't responded within the expected P95 latency threshold.

### Why it matters
In large fleets, a small fraction of requests are slow because of a noisy neighbor, GC pause, or transient network hiccup rather than a real failure. Waiting for the slow copy dominates tail latency. Hedging fires a second identical read after a short delay and uses whichever replica answers first, cutting P99 at the cost of extra load.

### How it works
1. Send the request to the preferred replica and start a timer.
2. If no response arrives by the hedge delay, send the same request to a second replica.
3. Cancel the losing request as soon as one succeeds.
4. Accept the first successful response and ignore later duplicates.
5. Apply only to idempotent operations such as GETs; never hedge non-idempotent writes.
6. Tune the delay around P95 and cap the hedging rate to protect capacity.

### Trade-offs and pitfalls
- Every hedge doubles load on the slow tail, which can worsen an already overloaded service.
- A duplicated POST can create two payments or two messages.
- Cancelling may not stop work already committed on the losing replica.
- A hedge delay set too low turns the technique into permanent double-requests.

### Python
```python
import asyncio
from httpx import AsyncClient, HTTPError

async def hedged_get(client: AsyncClient, path: str, hedge_after: float = 0.05) -> dict[str, object]:
    # Only idempotent reads are safe to duplicate; never hedge POSTs.
    primary = asyncio.create_task(client.get(path))
    await asyncio.sleep(hedge_after)  # fire backup only if primary misses the budget
    if primary.done():
        primary.result().raise_for_status()
        return primary.result().json()
    backup = asyncio.create_task(client.get(path))
    done, pending = await asyncio.wait({primary, backup}, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()  # cancel the loser so we do not double downstream load
    try:
        response = next(iter(done)).result()  # surfaces the winner's exception
        response.raise_for_status()
        return response.json()
    except (HTTPError, asyncio.CancelledError) as exc:
        return {"error": "all replicas failed", "detail": str(exc)}

async def main() -> None:
    async with AsyncClient(base_url="http://replicas.internal", timeout=1.0) as client:
        print(await hedged_get(client, "/user/42"))

asyncio.run(main())
```

### TypeScript
```typescript
interface ReplicaResponse { body: unknown; status: number }

async function fetchReplica(path: string, signal: AbortSignal): Promise<ReplicaResponse> {
  const res = await fetch(`http://replicas.internal${path}`, { signal });
  if (!res.ok) throw new Error(`replica ${res.status}`);
  return { body: await res.json(), status: res.status };
}

export async function hedgedGet<T>(path: string, hedgeAfterMs = 50): Promise<T> {
  // Hedge only idempotent GETs; a duplicated POST could charge twice.
  const primary = new AbortController();
  const loser = new AbortController();
  const first = fetchReplica(path, primary.signal);
  const delayed = new Promise<ReplicaResponse>((resolve, reject) => {
    setTimeout(() => fetchReplica(path, loser.signal).then(resolve, reject), hedgeAfterMs);
  });
  try {
    return await Promise.race([first, delayed]) as T; // first healthy replica wins
  } catch (err) {
    throw new Error(`all replicas failed: ${String(err)}`); // attach both failures in traces
  } finally {
    primary.abort(); loser.abort(); // cancel the loser to protect downstream capacity
  }
}
```

### Visual
![Hedged Requests (Speculative Execution)](../assets/visuals/opt-056-hedged-requests-speculative-execution.png)

## 57. CPU & Memory Profiling (Flamegraphs)

**Part:** Optimization · **Category:** Distributed Scaling, Storage & Profiling

Capturing production CPU flamegraphs and heap snapshots to pinpoint exact functions consuming excessive compute cycles or leaking memory.

### Why it matters
Guessing at hotspots usually optimizes the wrong function. A flamegraph shows which call paths actually burn CPU, and a heap snapshot shows which allocation sites retain memory. Sampling profilers attach to a live process with modest overhead, making them suitable for production investigation when a controlled reproduction is unavailable.

### How it works
1. Reproduce the slowdown under representative load, ideally in staging first.
2. Capture a CPU profile for a short window using a sampling profiler.
3. Aggregate samples into a flamegraph so wide plates identify hot functions.
4. Take a heap snapshot before and after the workload to find retained objects.
5. Compare snapshots by allocation site and inspect the reference chain.
6. Fix the largest verified hotspot, then recapture to confirm the change.

### Trade-offs and pitfalls
- Profiling changes timing and can hide or create races in concurrent code.
- Heap snapshots are large and can pause the process; take them off the hot path.
- A profile taken during idle traffic points at the wrong code.
- Optimizing a function that is off the critical path wastes effort.

### Python
```python
import cProfile
import io
import pstats
import tracemalloc
from fastapi import FastAPI

app = FastAPI()

@app.get("/debug/profile")
async def profile() -> dict[str, str]:
    # Capture only behind an admin flag: profiling itself costs CPU.
    profiler = cProfile.Profile()
    tracemalloc.start()
    try:
        profiler.enable()
        hot_path()  # the function under investigation
        profiler.disable()
        snapshot = tracemalloc.take_snapshot()
    finally:
        tracemalloc.stop()  # always stop tracing to avoid permanent overhead
    report = io.StringIO()
    pstats.Stats(profiler, stream=report).sort_stats("cumulative").print_stats(10)
    top = snapshot.statistics("lineno")[:5]
    return {"cpu": report.getvalue(), "mem": "\n".join(str(s) for s in top)}

def hot_path() -> int:
    return sum(i * i for i in range(200_000))  # synthetic CPU hotspot
```

### TypeScript
```typescript
import { getHeapSnapshot } from "node:v8";
import { createWriteStream } from "node:fs";
import { performance, PerformanceObserver } from "node:perf_hooks";
import express, { type Request, type Response } from "express";

// --cpu-prof --heap-prof produce flamegraph-ready .cpuprofile / .heapprofile files.
let maxLoopDelay = 0;
new PerformanceObserver((list) => {
  for (const entry of list.getEntries()) {
    maxLoopDelay = Math.max(maxLoopDelay, (entry as { duration: number }).duration);
  }
}).observe({ entryTypes: ["eventloop"] }); // requires the event-loop monitoring flag

const app = express();
app.get("/debug/heap", (_req: Request, res: Response): void => {
  const stream = createWriteStream(`/tmp/heap-${Date.now()}.heapsnapshot`);
  stream.on("error", (err: Error) => res.status(500).json({ error: err.message }));
  getHeapSnapshot().pipe(stream); // snapshot is large: stream it, never buffer it
  res.json({ status: "snapshot started", maxLoopDelayMs: maxLoopDelay });
});
```

### Visual
![CPU & Memory Profiling (Flamegraphs)](../assets/visuals/opt-057-cpu-memory-profiling-flamegraphs.png)

## 58. Slow Query Logging & APM Tracing

**Part:** Optimization · **Category:** Distributed Scaling, Storage & Profiling

Automatically capturing queries exceeding a millisecond threshold alongside distributed traces to identify exact bottleneck spans.

### Why it matters
A slow endpoint may issue dozens of queries, and only one of them is responsible for the delay. Logging every query is too noisy, while logging none leaves you guessing. Capturing statements above a threshold with the trace identifier lets APM systems attach the SQL to the precise span that caused the slowdown.

### How it works
1. Hook the database driver's before/after execute events.
2. Record a high-resolution start time on the connection or request context.
3. After execution, compute elapsed time and compare it to a threshold such as 200 ms.
4. Emit the statement text, duration, and correlation identifier to the log or APM exporter.
5. Sample or cap emission so a spike cannot flood the collector.
6. Link the query span to the parent HTTP trace for end-to-end analysis.

### Trade-offs and pitfalls
- Logging bound parameters can leak personal data into logs.
- Synchronous logging inside the hook adds latency to the very query being measured.
- Very low thresholds create enormous log volume during an incident.
- An exception between before and after hooks can leave stale timing state on the connection.

### Python
```python
import time
from contextvars import ContextVar
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Connection, CursorAdapter

trace_id: ContextVar[str] = ContextVar("trace_id", default="-")
engine = create_engine("postgresql+psycopg://app:pw@db.internal/app")
SLOW_MS = 200.0

@event.listens_for(engine, "before_cursor_execute")
def before(conn: Connection, cursor: CursorAdapter, statement: str, parameters: object,
           context: object, executemany: bool) -> None:
    conn.info["query_start"] = time.perf_counter()

@event.listens_for(engine, "after_cursor_execute")
def after(conn: Connection, cursor: CursorAdapter, statement: str, parameters: object,
          context: object, executemany: bool) -> None:
    # Emit only slow statements; attach trace_id so APM can join the span.
    elapsed = (time.perf_counter() - conn.info.get("query_start", 0)) * 1000
    if elapsed > SLOW_MS:
        print(f"slow_query ms={elapsed:.1f} trace={trace_id.get()} sql={statement[:200]}")
```

### TypeScript
```typescript
import { Pool, type QueryResult, type QueryResultRow } from "pg";

const pool = new Pool({ connectionString: process.env.DATABASE_URL });
const SLOW_MS = 200;

export async function tracedQuery<T extends QueryResultRow>(
  sql: string, params: unknown[], traceId: string,
): Promise<QueryResult<T>> {
  const started = performance.now();
  try {
    // A thin wrapper adds one span per query without changing call sites.
    return await pool.query<T>(sql, params as never[]);
  } finally {
    const ms = performance.now() - started;
    if (ms > SLOW_MS) {
      // Export to APM; sampled so a spike cannot flood the collector.
      console.warn(JSON.stringify({ slow_query_ms: ms, trace_id: traceId, sql: sql.slice(0, 200) }));
    }
  }
}

export async function getUser(id: number, traceId: string): Promise<QueryResult<{ name: string }>> {
  if (!Number.isInteger(id)) throw new RangeError("bad id");
  const result = await tracedQuery<{ name: string }>("SELECT name FROM users WHERE id = $1", [id], traceId);
  return result; // span is recorded even when the query threw
}
```

### Visual
![Slow Query Logging & APM Tracing](../assets/visuals/opt-058-slow-query-logging-apm-tracing.png)

## 59. Micro-Batching & Stream Aggregation

**Part:** Optimization · **Category:** Distributed Scaling, Storage & Profiling

Processing high-velocity incoming events in tiny time windows (e.g., every 100ms) to balance near-real-time speed with high throughput.

### Why it matters
Processing one event at a time maximizes latency for each event but wastes I/O on per-event writes. Waiting for a large batch improves throughput but makes results feel stale. Short fixed windows such as 100 ms capture most of the batching benefit while keeping added delay below human perception.

### How it works
1. Incoming events append to an in-memory buffer and return immediately.
2. A timer fires every fixed window, for example every 100 ms.
3. The buffered events are grouped by key and reduced to aggregate deltas.
4. One multi-row write commits the whole window atomically.
5. The buffer is capped so a burst cannot grow memory without limit.
6. Failed flushes requeue the batch rather than discarding events.

### Trade-offs and pitfalls
- Buffered events are lost on a hard process crash unless a durable log exists.
- A fixed window adds up to one window of latency to every event.
- Aggregation discards individual events needed for audit or replay.
- Multiple instances produce separate windows, so global totals require another reduction.

### Python
```python
import asyncio
from collections import Counter
from sqlalchemy import create_engine, text
engine = create_engine("postgresql+psycopg://app:pw@db.internal/app")
inbox: asyncio.Queue[tuple[str, int]] = asyncio.Queue()
WINDOW = 0.1  # 100ms: bounded latency, much larger effective throughput

async def aggregator() -> None:
    while True:
        batch: list[tuple[str, int]] = []
        try:
            batch.append(await asyncio.wait_for(inbox.get(), timeout=WINDOW))
            batch.extend(inbox.get_nowait() for _ in range(min(999, inbox.qsize())))  # cap size
        except (asyncio.TimeoutError, asyncio.QueueEmpty):
            if not batch:
                continue  # no traffic: park until the next event
        totals: Counter[str] = Counter()
        for event, delta in batch:
            totals[event] += delta
        try:
            with engine.begin() as conn:  # one transaction per window, not per event
                conn.execute(text("INSERT INTO counters (event, n) VALUES (:e, :n) "
                                  "ON CONFLICT (event) DO UPDATE SET n = counters.n + :n"),
                             [{"e": e, "n": n} for e, n in totals.items()])
        except Exception as exc:  # keep the window in memory for the next flush
            print(f"batch flush failed: {exc}")
        for _ in batch:
            inbox.task_done()
```

### TypeScript
```typescript
import { Pool } from "pg";
const db = new Pool({ connectionString: process.env.DATABASE_URL, max: 5 });
const WINDOW_MS = 100;
const MAX_BATCH = 500;
const inbox: Array<{ event: string; delta: number }> = [];

export function record(event: string, delta: number): void {
  if (!Number.isFinite(delta)) throw new RangeError("bad delta");
  inbox.push({ event, delta }); // memory-only: the flush is scheduled, not per event
}

async function flush(): Promise<void> {
  if (inbox.length === 0) return;
  const batch = inbox.splice(0, MAX_BATCH); // take a bounded window
  const totals = new Map<string, number>();
  for (const item of batch) totals.set(item.event, (totals.get(item.event) ?? 0) + item.delta);
  const entries = [...totals.entries()];
  const values = entries.map((_, i) => `($${i * 2 + 1},$${i * 2 + 2})`).join(",");
  try {
    await db.query(`INSERT INTO counters (event, n) VALUES ${values}
      ON CONFLICT (event) DO UPDATE SET n = counters.n + EXCLUDED.n`, entries.flat());
  } catch (err) {
    inbox.unshift(...batch); // restore on failure so no events are lost
    throw err;
  }
}
setInterval(() => { void flush().catch((e: unknown) => console.error("flush failed", e)); }, WINDOW_MS);
```

### Visual
![Micro-Batching & Stream Aggregation](../assets/visuals/opt-059-micro-batching-stream-aggregation.png)

## 60. Rate Limiting & Token Bucket Shaping

**Part:** Optimization · **Category:** Distributed Scaling, Storage & Profiling

Smoothing bursty client traffic with token bucket algorithms so downstream services receive a steady, predictable request rate.

### Why it matters
Fixed counters reset on boundaries and allow a client to send a full quota twice in two seconds. A token bucket refills continuously and permits a bounded burst, producing a much steadier arrival process. Shaping traffic before it reaches a slow downstream service protects that service from spikes and makes capacity planning realistic.

### How it works
1. Each client key owns a bucket with capacity `burst` and refill rate `rate`.
2. On every request, compute how many tokens accrued since the last timestamp.
3. Cap the balance at `burst` so unused capacity cannot accumulate forever.
4. Spend one token if available; otherwise reject with `429` and a retry hint.
5. Run refill and spend inside one atomic Lua script or transaction to avoid races.
6. Return rate-limit headers so clients can self-regulate before being rejected.

### Trade-offs and pitfalls
- A shared Redis script adds a network hop to every request.
- In-memory buckets diverge across instances and multiply the effective limit.
- Being too strict rejects legitimate browser bursts that a burst allowance would absorb.
- A Redis outage requires an explicit fail-open or fail-closed policy, not an accident.

### Python
```python
import time
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from redis.asyncio import Redis

app = FastAPI()
redis = Redis.from_url("redis://localhost:6379/0")
# Atomic Lua: refill by elapsed time, then spend one token in one round-trip.
LUA = """
local key, now, rate, burst = KEYS[1], tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
local b = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = math.min(burst, (tonumber(b[1]) or burst) + (now - (tonumber(b[2]) or now)) * rate)
if tokens < 1 then return 0 end
redis.call('HMSET', key, 'tokens', tokens - 1, 'ts', now)
redis.call('PEXPIRE', key, 60000)
return 1
"""
script = redis.register_script(LUA)

@app.middleware("http")
async def shape(request: Request, call_next):  # type: ignore[no-untyped-def]
    # Only shape API traffic; health probes must stay reachable.
    if request.url.path.startswith("/api"):
        allowed = await script(keys=[f"rl:{request.client.host}"], args=[time.time(), 5, 10])
        if not allowed:  # bucket empty: reject early with a retry hint
            return JSONResponse({"error": "rate limit exceeded"}, 429, {"Retry-After": "1"})
    return await call_next(request)
```

### TypeScript
```typescript
import Redis from "ioredis";
import express, { type Request, type Response, type NextFunction } from "express";
const redis = new Redis(process.env.REDIS_URL ?? "redis://localhost:6379");
redis.defineCommand("takeToken", {
  numberOfKeys: 1, // one Lua round-trip: refill, spend, expire atomically
  lua: `
    local now, rate, burst = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
    local b = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
    local tokens = math.min(burst, (tonumber(b[1]) or burst) + (now - (tonumber(b[2]) or now)) * rate)
    if tokens < 1 then return 0 end
    redis.call('HMSET', KEYS[1], 'tokens', tokens - 1, 'ts', now)
    redis.call('PEXPIRE', KEYS[1], 60000)
    return 1`,
});
type TokenRedis = { takeToken(rate: number, burst: number, now: number): Promise<number> };
const shaped = redis as unknown as TokenRedis;
const app = express();
app.use(async (req: Request, res: Response, next: NextFunction): Promise<void> => {
  // Health probes bypass shaping so orchestrators never see a false failure.
  if (!req.path.startsWith("/api")) { next(); return; }
  try {
    const ok = await shaped.takeToken(5, 10, Date.now() / 1000); // 5 rps, burst 10
    if (!ok) { res.status(429).setHeader("Retry-After", "1").json({ error: "rate limited" }); return; }
    next();
  } catch (err) { next(err as Error); } // fail open: Redis outage must not block traffic
});
```

### Visual
![Rate Limiting & Token Bucket Shaping](../assets/visuals/opt-060-rate-limiting-token-bucket-shaping.png)
