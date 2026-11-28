# Backend Optimization Concepts — 1 to 30

## 1. Composite & Covering Indexes

**Part:** Optimization · **Category:** Database Query & Schema Optimization

Creating multi-column indexes that contain all fields needed by a query so the database answers directly from the index without reading table rows.

### Why it matters
Composite and covering indexes turn expensive heap lookups into lightweight index-only reads, which is one of the highest-leverage database optimizations available. On high-traffic read paths, eliminating random table access can reduce query latency by orders of magnitude and lower I/O pressure on the storage layer. They are especially valuable for dashboards, feeds, and API endpoints that repeatedly filter and sort by the same columns.

### How it works
1. **Identify the query shape:** Inspect hot queries to find repeated `WHERE`, `JOIN`, and `ORDER BY` column combinations.
2. **Create a composite index:** Build an index on multiple columns in left-to-right order matching filter and sort predicates, e.g. `(tenant_id, status, created_at DESC)`.
3. **Add covering columns:** Include selected columns in the index (`INCLUDE` in PostgreSQL) so the engine can satisfy the query without touching the table heap.
4. **Verify with EXPLAIN:** Confirm the planner chooses an `Index Only Scan` or equivalent and that heap fetches drop.
5. **Maintain selectively:** Keep indexes aligned with real query patterns; unused indexes slow writes and consume memory.

### Trade-offs and pitfalls
- **Write amplification:** Every insert/update/delete must maintain each index, increasing write latency and storage.
- **Column order sensitivity:** A composite index on `(a, b)` cannot efficiently serve queries filtering only on `b`.
- **Index bloat:** Frequent updates can bloat B-tree indexes; periodic `REINDEX` or autovacuum tuning may be required.
- **Over-indexing:** Adding "just in case" indexes wastes RAM and can confuse the planner into picking suboptimal plans.

### Python
```python
from sqlalchemy import Column, DateTime, Index, Integer, String, create_engine, select, text
from sqlalchemy.orm import DeclarativeBase, Session

engine = create_engine("postgresql+psycopg://app:secret@localhost:5432/app", pool_pre_ping=True)


class Base(DeclarativeBase):
    pass


class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False)
    status = Column(String(32), nullable=False)
    created_at = Column(DateTime, nullable=False)
    total_cents = Column(Integer, nullable=False)

    # Covering composite index: filters + sort + selected column included.
    __table_args__ = (
        Index(
            "ix_orders_tenant_status_created_cover",
            "tenant_id",
            "status",
            text("created_at DESC"),
            postgresql_include=["total_cents"],
        ),
    )


def list_recent_paid_orders(session: Session, tenant_id: int, limit: int = 20) -> list[dict]:
    """Return recent paid orders using the covering index."""
    if limit <= 0 or limit > 100:
        raise ValueError("limit must be between 1 and 100")  # edge-case guard

    stmt = (
        select(Order.id, Order.created_at, Order.total_cents)
        .where(Order.tenant_id == tenant_id, Order.status == "paid")
        .order_by(Order.created_at.desc())
        .limit(limit)
    )
    rows = session.execute(stmt).mappings().all()
    return [dict(row) for row in rows]
```

### TypeScript
```typescript
import { Pool, QueryResultRow } from "pg";

interface RecentOrder {
  id: number;
  created_at: Date;
  total_cents: number;
}

const pool = new Pool({ connectionString: process.env.DATABASE_URL, max: 10 });

// Create covering index once during migration.
export async function ensureOrderIndex(): Promise<void> {
  await pool.query(`
    CREATE INDEX IF NOT EXISTS ix_orders_tenant_status_created_cover
    ON orders (tenant_id, status, created_at DESC)
    INCLUDE (total_cents);
  `);
}

export async function listRecentPaidOrders(tenantId: number, limit = 20): Promise<RecentOrder[]> {
  if (!Number.isInteger(limit) || limit <= 0 || limit > 100) {
    throw new Error("limit must be an integer between 1 and 100"); // edge-case guard
  }

  const sql = `
    SELECT id, created_at, total_cents
    FROM orders
    WHERE tenant_id = $1 AND status = 'paid'
    ORDER BY created_at DESC
    LIMIT $2;
  `;
  const result = await pool.query<QueryResultRow>(sql, [tenantId, limit]);
  return result.rows.map((row) => ({
    id: Number(row.id),
    created_at: new Date(row.created_at),
    total_cents: Number(row.total_cents),
  }));
}
```

### Visual
![Composite & Covering Indexes](../assets/visuals/opt-001-composite-covering-indexes.png)

## 2. Query Execution Plans (EXPLAIN ANALYZE)

**Part:** Optimization · **Category:** Database Query & Schema Optimization

Inspecting how the database engine executes a query to spot expensive full table scans, inefficient joins, or unused indexes.

### Why it matters
Slow queries are often symptoms of planner decisions, not just missing hardware. `EXPLAIN ANALYZE` reveals the actual execution path, row estimates, and time spent in each node, letting engineers optimize based on evidence rather than intuition. Making plan inspection a routine practice prevents regressions when data volume or distribution changes.

### How it works
1. **Capture the real query:** Use the exact SQL, parameters, and representative data volume from production-like environments.
2. **Run EXPLAIN ANALYZE:** Execute `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` to collect actual timing and I/O.
3. **Read the plan bottom-up:** Identify costly nodes such as `Seq Scan`, large `Sort`, or nested loops with high row counts.
4. **Compare estimates vs actuals:** Large mismatches indicate stale statistics or skewed data; run `ANALYZE` or adjust statistics targets.
5. **Apply targeted fixes:** Add indexes, rewrite joins, limit columns, or refresh statistics, then re-run to confirm improvement.

### Trade-offs and pitfalls
- **Execution overhead:** `EXPLAIN ANALYZE` actually runs the query; avoid running destructive or heavy queries blindly on production.
- **Plan volatility:** Plans change with data distribution, parameter values, and stats; a good plan today can regress tomorrow.
- **Misreading cost:** The planner's "cost" units are not milliseconds; use actual time and buffers for real performance decisions.
- **Snapshot bias:** Testing with small dev datasets can hide plans that only go bad at production scale.

### Python
```python
import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def explain_query_plan(session: Session, tenant_id: int, min_total_cents: int) -> dict[str, Any]:
    """Run EXPLAIN ANALYZE and return the parsed JSON plan."""
    if tenant_id <= 0:
        raise ValueError("tenant_id must be positive")  # edge-case guard

    # BUFFERS shows real I/O; FORMAT JSON makes plan machine-readable.
    stmt = text(
        """
        EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
        SELECT id, created_at, total_cents
        FROM orders
        WHERE tenant_id = :tenant_id AND total_cents >= :min_total_cents
        ORDER BY created_at DESC
        LIMIT 50
        """
    )
    result = session.execute(stmt, {"tenant_id": tenant_id, "min_total_cents": min_total_cents})
    plan = result.scalar_one()

    # Flag obvious regressions: sequential scan on large tables.
    root = plan[0]["Plan"]
    if root.get("Node Type") == "Seq Scan":
        plan[0]["warning"] = "Sequential scan detected; investigate missing index."
    return plan[0]
```

### TypeScript
```typescript
import { Pool } from "pg";

interface ExplainNode {
  "Node Type": string;
  "Actual Total Time": number;
  [key: string]: unknown;
}

interface ExplainPlan {
  Plan: ExplainNode;
  "Execution Time"?: number;
  warning?: string;
}

const pool = new Pool({ connectionString: process.env.DATABASE_URL });

export async function explainOrderQuery(tenantId: number, minTotalCents: number): Promise<ExplainPlan> {
  if (tenantId <= 0) {
    throw new Error("tenantId must be positive"); // edge-case guard
  }

  const sql = `
    EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
    SELECT id, created_at, total_cents
    FROM orders
    WHERE tenant_id = $1 AND total_cents >= $2
    ORDER BY created_at DESC
    LIMIT 50;
  `;
  const result = await pool.query<{ "QUERY PLAN": ExplainPlan[] }>(sql, [tenantId, minTotalCents]);
  const plan = result.rows[0]?.["QUERY PLAN"]?.[0];
  if (!plan) {
    throw new Error("No execution plan returned");
  }

  // Simple heuristic: flag sequential scans for follow-up.
  if (plan.Plan["Node Type"] === "Seq Scan") {
    plan.warning = "Sequential scan detected; verify index coverage.";
  }
  return plan;
}
```

### Visual
![Query Execution Plans (EXPLAIN ANALYZE)](../assets/visuals/opt-002-query-execution-plans-explain-analyze.png)

## 3. Cursor-Based (Keyset) Pagination

**Part:** Optimization · **Category:** Database Query & Schema Optimization

Replacing slow OFFSET queries with indexed pointer comparisons (WHERE id < last_seen_id) so deep page loads stay fast regardless of dataset size.

### Why it matters
Offset pagination forces the database to scan and discard all rows before the requested page, so page 10,000 becomes dramatically slower than page 1. Cursor-based pagination keeps response times nearly constant because it seeks directly to the last seen position through an index. For infinite scroll feeds, audit logs, and large admin tables, this is the difference between stable latency and escalating timeouts.

### How it works
1. **Choose a stable sort key:** Use a unique, indexed, monotonic column such as `(created_at, id)` to define deterministic ordering.
2. **Fetch one extra row:** Request `limit + 1` rows to determine whether another page exists.
3. **Return an opaque cursor:** Encode the last row's sort key(s) as a cursor token for the client.
4. **Apply keyset filter:** On the next request, query `WHERE (created_at, id) < (:cursor_created_at, :cursor_id)`.
5. **Keep index aligned:** Ensure a supporting composite index matches the filter and sort order exactly.

### Trade-offs and pitfalls
- **No random page jumps:** Clients cannot efficiently jump to "page 537"; keyset pagination is best for sequential navigation.
- **Sortable key requirement:** Mutable or non-unique sort columns cause duplicates or skipped rows unless paired with a unique tiebreaker.
- **Cursor opacity:** Exposing raw cursor values can leak implementation details; encode and validate them.
- **Complex filters:** Combining arbitrary filters and dynamic sorts requires careful index design to avoid falling back to scans.

### Python
```python
import base64
import json
from datetime import datetime

from fastapi import FastAPI, HTTPException, Query
from sqlalchemy import and_, desc, select
from sqlalchemy.orm import Session

from .db import SessionLocal
from .models import Order

app = FastAPI()


def encode_cursor(created_at: datetime, order_id: int) -> str:
    payload = json.dumps({"created_at": created_at.isoformat(), "id": order_id})
    return base64.urlsafe_b64encode(payload.encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, int]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        data = json.loads(raw)
        return datetime.fromisoformat(data["created_at"]), int(data["id"])
    except Exception as exc:  # edge-case: malformed cursor
        raise HTTPException(status_code=400, detail="Invalid cursor") from exc


@app.get("/orders")
def list_orders(limit: int = Query(20, ge=1, le=100), cursor: str | None = None) -> dict:
    with SessionLocal() as session:  # type: Session
        stmt = select(Order).order_by(desc(Order.created_at), desc(Order.id)).limit(limit + 1)
        if cursor:
            created_at, order_id = decode_cursor(cursor)
            # Keyset predicate uses same ordering as index for stable seek.
            stmt = stmt.where(
                (Order.created_at < created_at)
                | and_(Order.created_at == created_at, Order.id < order_id)
            )

        rows = session.execute(stmt).scalars().all()
        items = rows[:limit]
        next_cursor = None
        if len(rows) > limit:
            last = items[-1]
            next_cursor = encode_cursor(last.created_at, last.id)
        return {"items": [o.id for o in items], "next_cursor": next_cursor}
```

### TypeScript
```typescript
import express, { Request, Response } from "express";
import { Pool } from "pg";
import { z } from "zod";

const app = express();
const pool = new Pool({ connectionString: process.env.DATABASE_URL });

const querySchema = z.object({
  limit: z.coerce.number().int().min(1).max(100).default(20),
  cursor: z.string().optional(),
});

function decodeCursor(cursor: string): { createdAt: string; id: number } {
  try {
    const json = Buffer.from(cursor, "base64url").toString("utf8");
    const parsed = JSON.parse(json) as { createdAt: string; id: number };
    if (!parsed.createdAt || !Number.isInteger(parsed.id)) throw new Error("bad cursor");
    return parsed;
  } catch {
    throw new Error("Invalid cursor"); // edge-case guard
  }
}

app.get("/orders", async (req: Request, res: Response) => {
  const parsed = querySchema.safeParse(req.query);
  if (!parsed.success) return res.status(400).json({ error: parsed.error.flatten() });

  const { limit, cursor } = parsed.data;
  const params: unknown[] = [limit + 1];
  let where = "";
  if (cursor) {
    const { createdAt, id } = decodeCursor(cursor);
    params.push(createdAt, id);
    // Keyset filter: seek from last seen row instead of scanning offset.
    where = "WHERE (created_at, id) < ($2::timestamptz, $3::bigint)";
  }

  const sql = `SELECT id, created_at FROM orders ${where} ORDER BY created_at DESC, id DESC LIMIT $1`;
  const { rows } = await pool.query<{ id: number; created_at: Date }>(sql, params);
  const items = rows.slice(0, limit);
  const last = items[items.length - 1];
  const nextCursor = rows.length > limit
    ? Buffer.from(JSON.stringify({ createdAt: last.created_at, id: last.id })).toString("base64url")
    : null;
  return res.json({ items, next_cursor: nextCursor });
});
```

### Visual
![Cursor-Based (Keyset) Pagination](../assets/visuals/opt-003-cursor-based-keyset-pagination.png)

## 4. Eager Loading vs. Lazy Loading

**Part:** Optimization · **Category:** Database Query & Schema Optimization

Fetching related records upfront in a single join or IN query (eager) to eliminate repetitive N+1 database round-trips.

### Why it matters
Lazy loading feels convenient in ORM code, but it often hides an N+1 query pattern that explodes latency as data grows. Eager loading pulls required relations in predictable batches, making response time proportional to page size rather than page size times relation count. For APIs returning lists of entities with nested data, this is a baseline performance requirement.

### How it works
1. **Detect N+1 patterns:** Use query logs, APM traces, or ORM warnings to find repeated per-row queries.
2. **Choose loading strategy:** Use `joinedload` for one-to-one/small one-to-many, or `selectinload` for larger collections to avoid row multiplication.
3. **Load only needed relations:** Eager-load the fields required by the response, not every relationship on the model.
4. **Batch by query shape:** Ensure the ORM emits a bounded number of queries per request regardless of result count.
5. **Monitor query count:** Add tests or telemetry asserting maximum queries per endpoint.

### Trade-offs and pitfalls
- **Over-fetching:** Eager loading unnecessary relations wastes memory and bandwidth.
- **Join explosion:** `joinedload` on multiple one-to-many relations can multiply rows and create huge result sets.
- **Stale mental model:** Developers may assume access is "free" after eager loading and accidentally trigger lazy loads later.
- **Complex graphs:** Deeply nested eager loads can generate large SQL and slow planning; consider DTO-specific queries.

### Python
```python
from sqlalchemy import ForeignKey, String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, selectinload


class Base(DeclarativeBase):
    pass


class Author(Base):
    __tablename__ = "authors"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    books: Mapped[list["Book"]] = relationship(back_populates="author")


class Book(Base):
    __tablename__ = "books"
    id: Mapped[int] = mapped_column(primary_key=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("authors.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    author: Mapped[Author] = relationship(back_populates="books")


def list_authors_with_books(session: Session, limit: int = 20) -> list[dict]:
    if limit <= 0 or limit > 100:
        raise ValueError("limit must be between 1 and 100")  # edge-case guard

    # selectinload emits 1 query for authors + 1 for all related books.
    stmt = select(Author).options(selectinload(Author.books)).limit(limit)
    authors = session.execute(stmt).scalars().all()
    return [{"id": a.id, "name": a.name, "books": [b.title for b in a.books]} for a in authors]
```

### TypeScript
```typescript
import { Pool } from "pg";

interface AuthorRow {
  author_id: number;
  author_name: string;
  book_id: number | null;
  book_title: string | null;
}

interface AuthorDto {
  id: number;
  name: string;
  books: string[];
}

const pool = new Pool({ connectionString: process.env.DATABASE_URL });

export async function listAuthorsWithBooks(limit = 20): Promise<AuthorDto[]> {
  if (!Number.isInteger(limit) || limit <= 0 || limit > 100) {
    throw new Error("limit must be an integer between 1 and 100"); // edge-case guard
  }

  // Single query with JOIN avoids N+1 per-author lookups.
  const sql = `
    SELECT a.id AS author_id, a.name AS author_name, b.id AS book_id, b.title AS book_title
    FROM authors a
    LEFT JOIN books b ON b.author_id = a.id
    WHERE a.id IN (SELECT id FROM authors ORDER BY id LIMIT $1)
    ORDER BY a.id;
  `;
  const { rows } = await pool.query<AuthorRow>(sql, [limit]);

  const byId = new Map<number, AuthorDto>();
  for (const row of rows) {
    const existing = byId.get(row.author_id) ?? { id: row.author_id, name: row.author_name, books: [] };
    if (row.book_title) existing.books.push(row.book_title); // handle authors with no books
    byId.set(row.author_id, existing);
  }
  return [...byId.values()];
}
```

### Visual
![Eager Loading vs. Lazy Loading](../assets/visuals/opt-004-eager-loading-vs-lazy-loading.png)

## 5. Selective Column Fetching (SELECT Specific Fields)

**Part:** Optimization · **Category:** Database Query & Schema Optimization

Retrieving only the exact columns required instead of SELECT * to minimize disk I/O, memory allocation, and network transfer.

### Why it matters
`SELECT *` is convenient but expensive: it pulls wide columns, large JSON blobs, and fields the caller never uses. Over many requests, unnecessary columns increase database buffer pressure, network payloads, and application memory churn. Selecting only required fields keeps hot endpoints lean and makes schema evolution safer by reducing accidental coupling to unused columns.

### How it works
1. **Define response shape:** Start from the API DTO or UI needs, not from the table schema.
2. **Project required columns:** Write explicit `SELECT id, name, ...` queries or ORM projections.
3. **Avoid large blobs by default:** Exclude heavy columns like `body`, `metadata`, or `payload` unless explicitly requested.
4. **Measure payload impact:** Compare response size and query latency before/after projection.
5. **Enforce in code review:** Treat `SELECT *` in hot paths as a performance smell unless justified.

### Trade-offs and pitfalls
- **More maintenance:** Explicit column lists must be updated when response requirements change.
- **ORM misuse:** Fetching full entities then mapping to DTOs still loads unnecessary data from the database.
- **Premature trimming:** Omitting fields that clients soon need causes extra round-trips; align with real consumer contracts.
- **Hidden coupling:** Selecting extra "just in case" columns slowly recreates the `SELECT *` problem.

### Python
```python
from pydantic import BaseModel
from sqlalchemy import String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    display_name: Mapped[str] = mapped_column(String(120))
    bio: Mapped[str] = mapped_column(String(5000), default="")  # large, rarely needed
    password_hash: Mapped[str] = mapped_column(String(255))


class UserListItem(BaseModel):
    id: int
    email: str
    display_name: str


def list_users(session: Session, limit: int = 50) -> list[UserListItem]:
    if limit <= 0 or limit > 200:
        raise ValueError("limit must be between 1 and 200")  # edge-case guard

    # Project only fields needed by the list endpoint; skip bio/password_hash.
    stmt = select(User.id, User.email, User.display_name).order_by(User.id).limit(limit)
    rows = session.execute(stmt).mappings().all()
    return [UserListItem(**row) for row in rows]
```

### TypeScript
```typescript
import { Pool } from "pg";

interface UserListItem {
  id: number;
  email: string;
  displayName: string;
}

const pool = new Pool({ connectionString: process.env.DATABASE_URL });

export async function listUsers(limit = 50): Promise<UserListItem[]> {
  if (!Number.isInteger(limit) || limit <= 0 || limit > 200) {
    throw new Error("limit must be an integer between 1 and 200"); // edge-case guard
  }

  // Select only required columns; avoid large bio/avatar blobs on list endpoints.
  const sql = `
    SELECT id, email, display_name
    FROM users
    ORDER BY id
    LIMIT $1;
  `;
  const { rows } = await pool.query<{ id: number; email: string; display_name: string }>(sql, [limit]);
  return rows.map((row) => ({ id: row.id, email: row.email, displayName: row.display_name }));
}
```

### Visual
![Selective Column Fetching (SELECT Specific Fields)](../assets/visuals/opt-005-selective-column-fetching-select-specific-fields.png)

## 6. Batch Inserts & Bulk Updates

**Part:** Optimization · **Category:** Database Query & Schema Optimization

Grouping hundreds of individual INSERT or UPDATE statements into a single multi-row query to cut transaction overhead and network round-trips.

### Why it matters
Row-by-row writes pay per-statement overhead: parsing, planning, network latency, and transaction bookkeeping. When ingesting events, syncing imports, or updating counters, batching can turn minutes of work into seconds. Bulk operations also reduce lock churn and make throughput more predictable under load.

### How it works
1. **Collect records:** Buffer incoming items into bounded batches (e.g., 100–1000 rows) based on size or time.
2. **Use multi-row statements:** Issue `INSERT ... VALUES (...), (...), ...` or database bulk APIs instead of per-row inserts.
3. **Wrap in a transaction:** Commit each batch atomically to balance durability and overhead.
4. **Handle conflicts explicitly:** Use `ON CONFLICT`/upsert semantics where idempotency or deduplication is required.
5. **Chunk large jobs:** Split very large batches to avoid lock contention, long transactions, and memory spikes.

### Trade-offs and pitfalls
- **Error granularity:** A single bad row can fail an entire batch; validate inputs and consider per-row fallback for poison records.
- **Long transactions:** Oversized batches hold locks longer and increase replication lag.
- **Memory pressure:** Building huge parameter lists in application memory can backfire; cap batch size.
- **Upsert complexity:** Bulk conflict handling can mask data issues if `ON CONFLICT` targets are not carefully chosen.

### Python
```python
from sqlalchemy import Integer, String
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class ProductInventory(Base):
    __tablename__ = "product_inventory"
    sku: Mapped[str] = mapped_column(String(64), primary_key=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)


def bulk_upsert_inventory(session: Session, rows: list[dict[str, int | str]]) -> int:
    if not rows:
        return 0  # edge-case: nothing to write
    if len(rows) > 1000:
        raise ValueError("batch too large; chunk into <= 1000 rows")

    stmt = insert(ProductInventory).values(rows)
    # Upsert: increment quantity on conflict to keep ingestion idempotent.
    stmt = stmt.on_conflict_do_update(
        index_elements=[ProductInventory.sku],
        set_={"quantity": ProductInventory.quantity + stmt.excluded.quantity},
    )
    result = session.execute(stmt)
    session.commit()  # commit per batch for predictable transaction size
    return result.rowcount or 0
```

### TypeScript
```typescript
import { Pool } from "pg";

interface InventoryRow {
  sku: string;
  quantity: number;
}

const pool = new Pool({ connectionString: process.env.DATABASE_URL });

export async function bulkUpsertInventory(rows: InventoryRow[]): Promise<number> {
  if (rows.length === 0) return 0; // edge-case: nothing to write
  if (rows.length > 1000) throw new Error("batch too large; chunk into <= 1000 rows");

  // Build parameterized multi-row VALUES list: ($1,$2), ($3,$4), ...
  const values: unknown[] = [];
  const tuples = rows.map((row, i) => {
    const base = i * 2;
    values.push(row.sku, row.quantity);
    return `($${base + 1}, $${base + 2})`;
  });

  const sql = `
    INSERT INTO product_inventory (sku, quantity)
    VALUES ${tuples.join(", ")}
    ON CONFLICT (sku) DO UPDATE
    SET quantity = product_inventory.quantity + EXCLUDED.quantity;
  `;
  const result = await pool.query(sql, values);
  return result.rowCount ?? 0;
}
```

### Visual
![Batch Inserts & Bulk Updates](../assets/visuals/opt-006-batch-inserts-bulk-updates.png)

## 7. Partial & Filtered Indexes

**Part:** Optimization · **Category:** Database Query & Schema Optimization

Indexing only a relevant subset of rows (e.g., WHERE status = 'active') to keep index sizes small, fast, and memory-resident.

### Why it matters
Many tables contain mostly "cold" rows, but queries target a small hot subset such as active users, pending jobs, or undeleted records. Partial indexes focus storage and cache on exactly those rows, reducing index size and improving lookup speed. Smaller indexes are more likely to fit in memory, which translates directly into lower read latency.

### How it works
1. **Find selective predicates:** Identify queries that consistently filter on a stable condition like `status = 'pending'` or `deleted_at IS NULL`.
2. **Create a filtered index:** Add the predicate to the index definition so only matching rows are indexed.
3. **Match query predicates:** Ensure application queries include the same predicate so the planner can use the index.
4. **Compare size and plans:** Verify reduced index size and confirm planner selection with `EXPLAIN`.
5. **Revisit as data shifts:** If the filtered condition becomes less selective, the index benefit may shrink.

### Trade-offs and pitfalls
- **Predicate coupling:** The query must include a compatible predicate; otherwise the planner cannot use the partial index.
- **Limited reuse:** Highly specific indexes help one query pattern but may be useless for others.
- **Maintenance blind spots:** Developers may forget the index exists and create overlapping full indexes.
- **Changing semantics:** If business meaning of "active" changes, old partial indexes can become misleading or unused.

### Python
```python
from datetime import datetime, timezone

from sqlalchemy import DateTime, Index, String, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(String(32))
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[str] = mapped_column(String(2000))

    __table_args__ = (
        # Only index pending jobs - the hot set polled by workers.
        Index("ix_jobs_pending_run_at", "run_at", postgresql_where=text("status = 'pending'")),
    )


def claim_due_jobs(session: Session, limit: int = 100) -> list[int]:
    if limit <= 0 or limit > 500:
        raise ValueError("limit must be between 1 and 500")  # edge-case guard

    now = datetime.now(timezone.utc)
    stmt = (
        select(Job.id)
        .where(Job.status == "pending", Job.run_at <= now)  # predicate matches partial index
        .order_by(Job.run_at)
        .limit(limit)
    )
    return list(session.execute(stmt).scalars().all())
```

### TypeScript
```typescript
import { Pool } from "pg";

const pool = new Pool({ connectionString: process.env.DATABASE_URL });

export async function ensurePendingJobIndex(): Promise<void> {
  // Partial index keeps only pending jobs, reducing size and write cost.
  await pool.query(`
    CREATE INDEX IF NOT EXISTS ix_jobs_pending_run_at
    ON jobs (run_at)
    WHERE status = 'pending';
  `);
}

export async function claimDueJobs(limit = 100): Promise<number[]> {
  if (!Number.isInteger(limit) || limit <= 0 || limit > 500) {
    throw new Error("limit must be an integer between 1 and 500"); // edge-case guard
  }

  const sql = `
    SELECT id
    FROM jobs
    WHERE status = 'pending' AND run_at <= NOW()
    ORDER BY run_at
    LIMIT $1;
  `;
  const { rows } = await pool.query<{ id: number }>(sql, [limit]);
  return rows.map((r) => r.id);
}
```

### Visual
![Partial & Filtered Indexes](../assets/visuals/opt-007-partial-filtered-indexes.png)

## 8. Query Result Caching

**Part:** Optimization · **Category:** Database Query & Schema Optimization

Storing the output of expensive, deterministic SQL queries in memory so repeated identical queries skip database execution entirely.

### Why it matters
Some queries are expensive but stable over short windows: dashboards, aggregate counts, configuration lookups, and popular catalog pages. Caching their results removes repeated database work, freeing capacity for truly dynamic requests. It also smooths latency spikes during traffic bursts by serving hot responses from memory.

### How it works
1. **Pick cacheable queries:** Target deterministic, read-heavy queries with acceptable staleness windows.
2. **Build a cache key:** Include query parameters and schema/version context to avoid collisions.
3. **Check cache first:** On hit, return serialized result immediately; on miss, execute query.
4. **Store with TTL:** Set an expiration aligned with freshness requirements and invalidation tolerance.
5. **Invalidate on change:** Purge or update keys when underlying data changes, or rely on short TTLs for simplicity.

### Trade-offs and pitfalls
- **Stale reads:** Users may see outdated results until TTL expires or invalidation propagates.
- **Cache key bugs:** Missing parameters in keys cause incorrect data leakage across tenants or filters.
- **Memory cost:** Large cached payloads can evict more valuable keys; cache summaries, not giant blobs.
- **Invalidation complexity:** Event-driven invalidation is accurate but easy to get wrong in distributed systems.

### Python
```python
import hashlib
import json
from typing import Any

import redis
from sqlalchemy import text
from sqlalchemy.orm import Session

cache = redis.Redis.from_url("redis://localhost:6379/0", decode_responses=True)


def _cache_key(tenant_id: int) -> str:
    # Key includes tenant to prevent cross-tenant data leaks.
    raw = json.dumps({"query": "top_products", "tenant_id": tenant_id}, sort_keys=True)
    return "qcache:" + hashlib.sha256(raw.encode()).hexdigest()


def get_top_products(session: Session, tenant_id: int) -> list[dict[str, Any]]:
    if tenant_id <= 0:
        raise ValueError("tenant_id must be positive")  # edge-case guard

    key = _cache_key(tenant_id)
    cached = cache.get(key)
    if cached:
        return json.loads(cached)

    # Expensive aggregate query - cache its deterministic result.
    rows = session.execute(
        text(
            """
            SELECT product_id, SUM(quantity) AS units
            FROM order_items WHERE tenant_id = :tenant_id
            GROUP BY product_id ORDER BY units DESC LIMIT 10
            """
        ),
        {"tenant_id": tenant_id},
    ).mappings().all()
    payload = [dict(r) for r in rows]
    cache.setex(key, 60, json.dumps(payload))  # TTL balances freshness and load
    return payload
```

### TypeScript
```typescript
import crypto from "node:crypto";
import { Redis } from "ioredis";
import { Pool } from "pg";

const redis = new Redis(process.env.REDIS_URL ?? "redis://localhost:6379");
const pool = new Pool({ connectionString: process.env.DATABASE_URL });

interface TopProduct {
  product_id: number;
  units: number;
}

function cacheKey(tenantId: number): string {
  const raw = JSON.stringify({ query: "top_products", tenantId });
  return `qcache:${crypto.createHash("sha256").update(raw).digest("hex")}`;
}

export async function getTopProducts(tenantId: number): Promise<TopProduct[]> {
  if (tenantId <= 0) throw new Error("tenantId must be positive"); // edge-case guard

  const key = cacheKey(tenantId);
  const cached = await redis.get(key);
  if (cached) return JSON.parse(cached) as TopProduct[];

  const { rows } = await pool.query<TopProduct>(
    `SELECT product_id, SUM(quantity)::int AS units
     FROM order_items WHERE tenant_id = $1
     GROUP BY product_id ORDER BY units DESC LIMIT 10`,
    [tenantId],
  );
  await redis.set(key, JSON.stringify(rows), "EX", 60); // short TTL for freshness
  return rows;
}
```

### Visual
![Query Result Caching](../assets/visuals/opt-008-query-result-caching.png)

## 9. Index-Only Scans

**Part:** Optimization · **Category:** Database Query & Schema Optimization

Structuring queries and indexes so the database engine retrieves all requested values solely from index pages without touching heap storage.

### Why it matters
Even with an index, the database may still fetch each matching row from the table heap, causing random I/O. Index-only scans avoid that heap access when all requested columns are available in the index and visibility information allows it. This can significantly reduce latency for tight, high-frequency lookup queries.

### How it works
1. **Identify narrow hot queries:** Find queries that select a small set of columns repeatedly.
2. **Include needed columns:** Create a covering index with those columns in key or `INCLUDE` position.
3. **Keep table visibility healthy:** In PostgreSQL, vacuuming updates the visibility map so index-only scans can skip heap checks.
4. **Verify plan:** Use `EXPLAIN` to confirm `Index Only Scan` and low heap fetches.
5. **Monitor heap fetches:** Rising heap fetches often indicate vacuum lag or heavy updates.

### Trade-offs and pitfalls
- **Write and storage cost:** Wider indexes consume more disk and slow writes.
- **Vacuum dependency:** In MVCC systems, stale visibility maps force heap fetches, eroding the benefit.
- **Planner choice:** The planner may still prefer a sequential scan for large result sets.
- **Narrow applicability:** Works best for selective queries with stable, small projections.

### Python
```python
from sqlalchemy import Index, String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)

    # Covering index supports index-only scan for status+email lookups.
    __table_args__ = (Index("ix_customers_status_email", "status", postgresql_include=["email"]),)


def list_active_customer_emails(session: Session, limit: int = 100) -> list[str]:
    if limit <= 0 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")  # edge-case guard

    # Query touches only indexed columns, enabling index-only scan.
    stmt = select(Customer.email).where(Customer.status == "active").limit(limit)
    emails = session.execute(stmt).scalars().all()
    return list(emails)
```

### TypeScript
```typescript
import { Pool } from "pg";

const pool = new Pool({ connectionString: process.env.DATABASE_URL });

export async function ensureCustomerIndex(): Promise<void> {
  // INCLUDE(email) lets Postgres answer the query from index pages.
  await pool.query(`
    CREATE INDEX IF NOT EXISTS ix_customers_status_email
    ON customers (status) INCLUDE (email);
  `);
}

export async function listActiveCustomerEmails(limit = 100): Promise<string[]> {
  if (!Number.isInteger(limit) || limit <= 0 || limit > 1000) {
    throw new Error("limit must be an integer between 1 and 1000"); // edge-case guard
  }

  const sql = `SELECT email FROM customers WHERE status = 'active' LIMIT $1;`;
  const { rows } = await pool.query<{ email: string }>(sql, [limit]);
  return rows.map((r) => r.email);
}
```

### Visual
![Index-Only Scans](../assets/visuals/opt-009-index-only-scans.png)

## 10. Database Partition Pruning

**Part:** Optimization · **Category:** Database Query & Schema Optimization

Splitting massive tables by date or region so queries automatically skip scanning irrelevant partitions.

### Why it matters
As tables grow into tens or hundreds of millions of rows, indexes alone may not keep queries fast or maintenance manageable. Partitioning lets the planner ignore entire partitions that cannot contain matching rows, reducing scan scope dramatically. It also improves operational tasks like archiving old data, vacuuming, and bulk deletes.

### How it works
1. **Choose a partition key:** Pick a column with predictable query filters, commonly time (`created_at`) or tenant/region.
2. **Create partitioned table:** Define range/list/hash partitions and matching constraints or native partition declarations.
3. **Route writes correctly:** Ensure inserts land in the proper partition; create future partitions ahead of time.
4. **Query with partition key:** Include the partition column in `WHERE` clauses so the planner can prune.
5. **Maintain lifecycle:** Detach or archive old partitions instead of running massive row deletes.

### Trade-offs and pitfalls
- **Key rigidity:** Queries that omit the partition key may scan all partitions, losing the benefit.
- **Operational overhead:** Partition creation, retention, and migration add process complexity.
- **Too many partitions:** Excessive partition counts can increase planning time and metadata overhead.
- **Cross-partition queries:** Aggregations spanning many partitions can still be expensive.

### Python
```python
from datetime import date, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session


def ensure_monthly_partition(session: Session, month_start: date) -> None:
    """Create a monthly partition for an event log table if missing."""
    if month_start.day != 1:
        raise ValueError("month_start must be the first day of a month")  # edge-case guard

    # Deterministic partition bounds for idempotent migrations.
    next_month = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    name = f"events_{month_start:%Y_%m}"
    session.execute(
        text(
            f"""
            CREATE TABLE IF NOT EXISTS {name}
            PARTITION OF events
            FOR VALUES FROM (:start) TO (:end);
            """
        ),
        {"start": month_start.isoformat(), "end": next_month.isoformat()},
    )
    session.commit()


def fetch_recent_events(session: Session, tenant_id: int, start: date, end: date) -> list[dict]:
    if end < start:
        raise ValueError("end must be >= start")  # edge-case guard

    # Including event_date enables partition pruning.
    rows = session.execute(
        text(
            """
            SELECT id, event_date, type
            FROM events
            WHERE tenant_id = :tenant_id
              AND event_date >= :start AND event_date < :end
            ORDER BY event_date DESC
            LIMIT 100
            """
        ),
        {"tenant_id": tenant_id, "start": start.isoformat(), "end": end.isoformat()},
    ).mappings().all()
    return [dict(r) for r in rows]
```

### TypeScript
```typescript
import { Pool } from "pg";

const pool = new Pool({ connectionString: process.env.DATABASE_URL });

export async function ensureMonthlyPartition(monthStart: string): Promise<void> {
  const start = new Date(monthStart);
  if (Number.isNaN(start.getTime()) || start.getUTCDate() !== 1) {
    throw new Error("monthStart must be an ISO date at first day of month"); // edge-case guard
  }

  const end = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + 1, 1));
  const name = `events_${start.getUTCFullYear()}_${String(start.getUTCMonth() + 1).padStart(2, "0")}`;
  // Create partition so future inserts and pruned reads have a target.
  await pool.query(
    `CREATE TABLE IF NOT EXISTS ${name} PARTITION OF events FOR VALUES FROM ($1) TO ($2);`,
    [start.toISOString().slice(0, 10), end.toISOString().slice(0, 10)],
  );
}

export async function fetchRecentEvents(tenantId: number, start: string, end: string) {
  if (end < start) throw new Error("end must be >= start"); // edge-case guard
  const sql = `
    SELECT id, event_date, type
    FROM events
    WHERE tenant_id = $1 AND event_date >= $2 AND event_date < $3
    ORDER BY event_date DESC
    LIMIT 100;
  `;
  const { rows } = await pool.query(sql, [tenantId, start, end]);
  return rows;
}
```

### Visual
![Database Partition Pruning](../assets/visuals/opt-010-database-partition-pruning.png)

## 11. Avoiding SELECT COUNT(*) on Huge Tables

**Part:** Optimization · **Category:** Database Query & Schema Optimization

Using approximate row counts from database statistics or maintaining counter caches instead of scanning millions of rows for exact totals.

### Why it matters
Exact `COUNT(*)` on large tables can be surprisingly expensive, especially under MVCC where visibility checks prevent simple index-only shortcuts. On busy dashboards or paginated APIs, repeated exact counts can dominate database time. Using estimates or maintained counters keeps UI responsive while reserving exact counts for cases that truly need them.

### How it works
1. **Classify the need:** Decide whether the consumer needs an exact count or an approximate/fast one.
2. **Use planner stats for estimates:** Read `pg_class.reltuples` or `EXPLAIN` estimates for approximate totals.
3. **Maintain counter caches:** For exact-but-fast counts, increment/decrement counters transactionally on writes.
4. **Expose semantics clearly:** Label approximate counts in APIs/UI to avoid misleading users.
5. **Reconcile periodically:** Run occasional exact recount jobs to repair counter drift.

### Trade-offs and pitfalls
- **Approximation error:** Statistics-based counts can be stale after bulk writes or autovacuum lag.
- **Counter drift:** Bugs, failed transactions, or manual data fixes can desync counter caches.
- **Write overhead:** Maintaining counters adds contention on hot rows; shard counters when needed.
- **Product expectations:** Some domains (billing, compliance) require exact counts and cannot use estimates.

### Python
```python
from sqlalchemy import text
from sqlalchemy.orm import Session


def estimate_table_rows(session: Session, table_name: str) -> int:
    # Allow-list table names to avoid SQL injection in identifier position.
    allowed = {"orders", "events", "users"}
    if table_name not in allowed:
        raise ValueError("table_name not allowed")  # edge-case guard

    # reltuples is a planner estimate: fast, but approximate.
    row = session.execute(
        text("SELECT GREATEST(reltuples::bigint, 0) AS estimate FROM pg_class WHERE relname = :t"),
        {"t": table_name},
    ).mappings().first()
    return int(row["estimate"]) if row else 0


def get_exact_count_from_cache(session: Session, metric_key: str) -> int:
    # Counter cache table maintained by triggers/jobs for exact fast reads.
    row = session.execute(
        text("SELECT value FROM counter_cache WHERE metric_key = :k"),
        {"k": metric_key},
    ).mappings().first()
    if row is None:
        raise LookupError(f"counter {metric_key} not initialized")  # edge-case guard
    return int(row["value"])
```

### TypeScript
```typescript
import { Pool } from "pg";

const pool = new Pool({ connectionString: process.env.DATABASE_URL });

export async function estimateTableRows(tableName: string): Promise<number> {
  const allowed = new Set(["orders", "events", "users"]);
  if (!allowed.has(tableName)) {
    throw new Error("tableName not allowed"); // edge-case guard: prevent identifier injection
  }

  // Fast approximate count from planner statistics.
  const { rows } = await pool.query<{ estimate: string }>(
    "SELECT GREATEST(reltuples::bigint, 0) AS estimate FROM pg_class WHERE relname = $1",
    [tableName],
  );
  return rows[0] ? Number(rows[0].estimate) : 0;
}

export async function getExactCountFromCache(metricKey: string): Promise<number> {
  const { rows } = await pool.query<{ value: string }>(
    "SELECT value FROM counter_cache WHERE metric_key = $1",
    [metricKey],
  );
  if (!rows[0]) throw new Error(`counter ${metricKey} not initialized`); // edge-case guard
  return Number(rows[0].value);
}
```

### Visual
![Avoiding SELECT COUNT(*) on Huge Tables](../assets/visuals/opt-011-avoiding-select-count-on-huge-tables.png)

## 12. Denormalization for Read-Heavy Paths

**Part:** Optimization · **Category:** Database Query & Schema Optimization

Pre-joining or duplicating frequently read fields onto a single table to eliminate costly multi-table JOIN operations on hot endpoints.

### Why it matters
Normalized schemas are great for write integrity, but read-heavy endpoints often pay for the same joins repeatedly. Denormalizing selected fields can cut query complexity, reduce latency, and simplify caching for hot paths like feeds, search listings, or order summaries. The key is to denormalize deliberately where read volume justifies the extra write coordination.

### How it works
1. **Measure read hotspots:** Identify endpoints dominated by join-heavy queries and high read QPS.
2. **Pick stable duplicated fields:** Copy fields that change infrequently, such as `author_name` on articles.
3. **Define source of truth:** Keep the normalized table authoritative; treat denormalized columns as derived.
4. **Sync on writes:** Update denormalized fields via transactions, triggers, or async events.
5. **Backfill and verify:** Populate existing rows and add checks to detect drift.

### Trade-offs and pitfalls
- **Update anomalies:** Duplicated data can drift if sync logic misses edge cases or partial failures.
- **Write complexity:** Every source update may fan out to many denormalized rows.
- **Storage growth:** Duplicating columns and text increases table size and cache footprint.
- **Over-denormalization:** Copying volatile or rarely read fields adds cost without meaningful benefit.

### Python
```python
from sqlalchemy import ForeignKey, String, select, update
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class Author(Base):
    __tablename__ = "authors"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))


class Article(Base):
    __tablename__ = "articles"
    id: Mapped[int] = mapped_column(primary_key=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("authors.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    # Denormalized for fast reads; authors.name remains source of truth.
    author_name: Mapped[str] = mapped_column(String(120))


def rename_author(session: Session, author_id: int, new_name: str) -> None:
    if not new_name.strip():
        raise ValueError("new_name cannot be empty")  # edge-case guard

    # Update source and denormalized copies in one transaction to avoid drift.
    author = session.get(Author, author_id)
    if author is None:
        raise LookupError("author not found")
    author.name = new_name
    session.execute(
        update(Article).where(Article.author_id == author_id).values(author_name=new_name)
    )
    session.commit()
```

### TypeScript
```typescript
import { Pool, PoolClient } from "pg";

const pool = new Pool({ connectionString: process.env.DATABASE_URL });

export async function renameAuthor(authorId: number, newName: string): Promise<void> {
  if (!newName.trim()) throw new Error("newName cannot be empty"); // edge-case guard

  const client: PoolClient = await pool.connect();
  try {
    await client.query("BEGIN");
    const updated = await client.query("UPDATE authors SET name = $1 WHERE id = $2 RETURNING id", [newName, authorId]);
    if (updated.rowCount === 0) throw new Error("author not found");

    // Keep denormalized read model in sync within same transaction.
    await client.query("UPDATE articles SET author_name = $1 WHERE author_id = $2", [newName, authorId]);
    await client.query("COMMIT");
  } catch (err) {
    await client.query("ROLLBACK"); // preserve consistency on failure
    throw err;
  } finally {
    client.release();
  }
}
```

### Visual
![Denormalization for Read-Heavy Paths](../assets/visuals/opt-012-denormalization-for-read-heavy-paths.png)

## 13. Cache-Aside (Lazy Loading Cache)

**Part:** Optimization · **Category:** Caching Strategies & Memory Management

Checking the cache first on a read; on a cache miss, querying the database, returning the result, and populating the cache for next time.

### Why it matters
Cache-aside is the most common and pragmatic caching pattern because the application stays in control of both database and cache. It works well for read-heavy data where occasional misses are acceptable and freshness can be managed with TTLs or invalidation. When applied to hot keys, it can remove a large fraction of database reads with minimal architectural complexity.

### How it works
1. **Compute cache key:** Derive a deterministic key from resource identity and relevant parameters.
2. **Read cache first:** Return immediately on a hit.
3. **Load on miss:** Query the database or downstream service when the key is absent.
4. **Populate cache:** Store the result with a TTL before returning to the caller.
5. **Invalidate on writes:** Delete or update affected keys when source data changes.

### Trade-offs and pitfalls
- **Cache stampede:** Many concurrent misses can overload the database; combine with singleflight/locking.
- **Stale data:** TTL-based freshness can serve outdated values; invalidation must cover all write paths.
- **Cold start penalty:** Empty caches after deploys cause latency spikes until warmed.
- **Serialization overhead:** Large objects cost CPU and memory to serialize/deserialize; cache compact shapes.

### Python
```python
import json
from typing import Any

import redis
from sqlalchemy import text
from sqlalchemy.orm import Session

r = redis.Redis.from_url("redis://localhost:6379/0", decode_responses=True)


def get_user_profile(session: Session, user_id: int) -> dict[str, Any]:
    if user_id <= 0:
        raise ValueError("user_id must be positive")  # edge-case guard

    key = f"user:profile:{user_id}"
    cached = r.get(key)
    if cached:
        return json.loads(cached)  # cache hit: skip DB

    row = session.execute(
        text("SELECT id, name, email FROM users WHERE id = :id"),
        {"id": user_id},
    ).mappings().first()
    if row is None:
        raise LookupError("user not found")  # edge-case: missing record

    profile = dict(row)
    r.setex(key, 300, json.dumps(profile))  # populate cache with 5-minute TTL
    return profile
```

### TypeScript
```typescript
import { Redis } from "ioredis";
import { Pool } from "pg";

const redis = new Redis(process.env.REDIS_URL ?? "redis://localhost:6379");
const pool = new Pool({ connectionString: process.env.DATABASE_URL });

interface UserProfile {
  id: number;
  name: string;
  email: string;
}

export async function getUserProfile(userId: number): Promise<UserProfile> {
  if (userId <= 0) throw new Error("userId must be positive"); // edge-case guard

  const key = `user:profile:${userId}`;
  const cached = await redis.get(key);
  if (cached) return JSON.parse(cached) as UserProfile; // cache hit

  const { rows } = await pool.query<UserProfile>(
    "SELECT id, name, email FROM users WHERE id = $1",
    [userId],
  );
  const profile = rows[0];
  if (!profile) throw new Error("user not found"); // edge-case: missing record

  await redis.set(key, JSON.stringify(profile), "EX", 300); // 5-minute TTL
  return profile;
}
```

### Visual
![Cache-Aside (Lazy Loading Cache)](../assets/visuals/opt-013-cache-aside-lazy-loading-cache.png)

## 14. Write-Through & Write-Behind Caching

**Part:** Optimization · **Category:** Caching Strategies & Memory Management

Updating the cache synchronously with the database (write-through) or asynchronously in batches (write-behind) to keep hot data fresh.

### Why it matters
Read-heavy systems suffer when caches go stale immediately after writes. Write-through keeps cache and database aligned on every write, simplifying reads. Write-behind absorbs bursty writes by buffering updates and flushing asynchronously, improving write latency at the cost of stronger durability considerations. Choosing the right mode depends on whether freshness or write throughput is the dominant concern.

### How it works
1. **Select write path:** Use write-through for strong read-after-write freshness; write-behind for high write throughput.
2. **Write-through flow:** On update, write database first (or atomically per system guarantees), then update cache before acknowledging.
3. **Write-behind flow:** On update, write cache and enqueue a durable background job to persist later.
4. **Handle failures:** Retry async flushes and reconcile on startup; detect and alert on queue lag.
5. **Protect invariants:** Avoid write-behind for data that cannot tolerate loss or reordering.

### Trade-offs and pitfalls
- **Write latency:** Write-through adds cache write latency to every request.
- **Data loss risk:** Write-behind can lose updates if buffers are not durable across crashes.
- **Ordering issues:** Async flushes can reorder updates; use per-key sequencing.
- **Consistency complexity:** Dual-write systems need careful failure handling to avoid cache/DB divergence.

### Python
```python
import json
from dataclasses import dataclass

import redis
from sqlalchemy import text
from sqlalchemy.orm import Session

r = redis.Redis.from_url("redis://localhost:6379/0", decode_responses=True)


@dataclass
class UserProfile:
    user_id: int
    name: str


def write_through_update(session: Session, profile: UserProfile) -> None:
    if profile.user_id <= 0 or not profile.name.strip():
        raise ValueError("invalid profile")  # edge-case guard

    # Update DB first, then cache, so reads never see a cache-only write.
    session.execute(
        text("UPDATE users SET name = :name WHERE id = :id"),
        {"name": profile.name, "id": profile.user_id},
    )
    session.commit()
    r.setex(f"user:profile:{profile.user_id}", 300, json.dumps(profile.__dict__))


def write_behind_enqueue(profile: UserProfile) -> None:
    if profile.user_id <= 0:
        raise ValueError("invalid profile")  # edge-case guard

    # Write cache immediately for fast reads; persist asynchronously via queue.
    r.setex(f"user:profile:{profile.user_id}", 300, json.dumps(profile.__dict__))
    r.xadd("user_profile_writeback", {"user_id": profile.user_id, "name": profile.name})
```

### TypeScript
```typescript
import { Redis } from "ioredis";
import { Pool } from "pg";

const redis = new Redis(process.env.REDIS_URL ?? "redis://localhost:6379");
const pool = new Pool({ connectionString: process.env.DATABASE_URL });

interface UserProfile {
  userId: number;
  name: string;
}

export async function writeThroughUpdate(profile: UserProfile): Promise<void> {
  if (profile.userId <= 0 || !profile.name.trim()) throw new Error("invalid profile"); // edge-case guard

  // Commit DB before updating cache to keep cache authoritative on success.
  await pool.query("UPDATE users SET name = $1 WHERE id = $2", [profile.name, profile.userId]);
  await redis.set(`user:profile:${profile.userId}`, JSON.stringify(profile), "EX", 300);
}

export async function writeBehindEnqueue(profile: UserProfile): Promise<void> {
  if (profile.userId <= 0) throw new Error("invalid profile"); // edge-case guard

  // Fast path: update cache now, enqueue durable write-back for async persistence.
  await redis.set(`user:profile:${profile.userId}`, JSON.stringify(profile), "EX", 300);
  await redis.xadd("user_profile_writeback", "*", "userId", String(profile.userId), "name", profile.name);
}
```

### Visual
![Write-Through & Write-Behind Caching](../assets/visuals/opt-014-write-through-write-behind-caching.png)

## 15. Cache Stampede Prevention (Request Coalescing / Singleflight)

**Part:** Optimization · **Category:** Caching Strategies & Memory Management

Ensuring that when a popular cache key expires, only one request recomputes the value while concurrent requests wait for that single result.

### Why it matters
A hot key expiring under load can trigger thousands of simultaneous cache misses, all hammering the database at once. This "thundering herd" can cascade into timeouts and outages far worse than the original miss. Singleflight/request coalescing collapses duplicate work so one recomputation serves many waiters.

### How it works
1. **Detect miss:** On cache miss, attempt to become the leader for that key.
2. **Acquire lock/singleflight slot:** Use an in-process singleflight and/or distributed lock with short TTL.
3. **Leader recomputes:** The leader queries the source of truth and writes the refreshed cache value.
4. **Followers wait or serve stale:** Other requests await the leader result or return stale-while-revalidate data.
5. **Release safely:** Always release lock/slot in `finally`; include lock TTL to avoid deadlocks on crashes.

### Trade-offs and pitfalls
- **Lock contention:** Poorly scoped locks can serialize unrelated work; lock per key, not globally.
- **Deadlock/crash risk:** Without TTL and proper release, a crashed leader can block recomputation.
- **Added latency for followers:** Waiters pay coordination overhead; for some keys, serving stale is better.
- **Local-only singleflight:** In multi-instance deployments, in-process singleflight must be paired with distributed coordination.

### Python
```python
import asyncio
import json
from typing import Any

import redis.asyncio as redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

r = redis.from_url("redis://localhost:6379/0", decode_responses=True)
_inflight: dict[str, asyncio.Future] = {}  # process-local singleflight


async def get_product_cached(session: AsyncSession, product_id: int) -> dict[str, Any]:
    if product_id <= 0:
        raise ValueError("product_id must be positive")  # edge-case guard

    key = f"product:{product_id}"
    cached = await r.get(key)
    if cached:
        return json.loads(cached)

    # Coalesce concurrent misses in the same process.
    if key in _inflight:
        return await _inflight[key]

    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    _inflight[key] = fut
    try:
        # Distributed lock prevents cross-instance stampede.
        async with r.lock(f"lock:{key}", timeout=5, blocking_timeout=3):
            cached = await r.get(key)
            if cached:  # another instance may have filled it
                result = json.loads(cached)
            else:
                row = (await session.execute(text("SELECT id, name, price_cents FROM products WHERE id=:id"), {"id": product_id})).mappings().first()
                if row is None:
                    raise LookupError("product not found")
                result = dict(row)
                await r.setex(key, 120, json.dumps(result))
        fut.set_result(result)
        return result
    except Exception as exc:
        fut.set_exception(exc)
        raise
    finally:
        _inflight.pop(key, None)  # always release local slot
```

### TypeScript
```typescript
import { Redis } from "ioredis";
import { Pool } from "pg";

const redis = new Redis(process.env.REDIS_URL ?? "redis://localhost:6379");
const pool = new Pool({ connectionString: process.env.DATABASE_URL });
const inflight = new Map<string, Promise<Record<string, unknown>>>(); // process-local singleflight

export async function getProductCached(productId: number): Promise<Record<string, unknown>> {
  if (productId <= 0) throw new Error("productId must be positive"); // edge-case guard

  const key = `product:${productId}`;
  const cached = await redis.get(key);
  if (cached) return JSON.parse(cached) as Record<string, unknown>;

  const existing = inflight.get(key);
  if (existing) return existing; // coalesce concurrent misses

  const work = (async () => {
    const lockKey = `lock:${key}`;
    const token = `${process.pid}:${Date.now()}`;
    const locked = await redis.set(lockKey, token, "EX", 5, "NX"); // distributed lock
    try {
      if (locked !== "OK") {
        await new Promise((r) => setTimeout(r, 100)); // brief wait for leader
        const afterWait = await redis.get(key);
        if (afterWait) return JSON.parse(afterWait) as Record<string, unknown>;
      }
      const { rows } = await pool.query("SELECT id, name, price_cents FROM products WHERE id = $1", [productId]);
      if (!rows[0]) throw new Error("product not found");
      await redis.set(key, JSON.stringify(rows[0]), "EX", 120);
      return rows[0] as Record<string, unknown>;
    } finally {
      if (locked === "OK") await redis.del(lockKey); // release distributed lock
    }
  })();

  inflight.set(key, work);
  try {
    return await work;
  } finally {
    inflight.delete(key); // always release local singleflight
  }
}
```

### Visual
![Cache Stampede Prevention (Request Coalescing / Singleflight)](../assets/visuals/opt-015-cache-stampede-prevention-request-coalescing-singlef.png)
## 16. Cache Eviction Policies (LRU, LFU, ARC)

**Part:** Optimization · **Category:** Caching Strategies & Memory Management

Configuring memory limits using Least Recently Used (LRU) or Least Frequently Used (LFU) algorithms so hot data stays cached while stale data drops.

### Why it matters
Caches have finite memory, so eviction policy determines which data survives under pressure. A poor policy can evict hot keys and keep one-hit wonders, causing low hit rates and wasted work. Choosing and tuning LRU/LFU/ARC according to access patterns directly affects latency, database load, and infrastructure cost.

### How it works
1. **Measure access patterns:** Determine whether recency (LRU) or frequency (LFU) better predicts future access.
2. **Set memory limits:** Configure `maxmemory` and an eviction policy in Redis or in-process caches.
3. **Instrument hit/miss rates:** Track hit ratio, evictions, and memory fragmentation.
4. **Tune TTLs and sizes:** Avoid caching huge rarely used objects; constrain value size.
5. **Test under load:** Simulate real traffic distribution to validate policy choice before rollout.

### Trade-offs and pitfalls
- **LRU scan resistance:** LRU can be polluted by one-time scans that evict genuinely hot items.
- **LFU staleness:** LFU may retain formerly popular keys too long; decay/aging configuration matters.
- **Memory fragmentation:** Eviction does not fix fragmentation; monitor allocator behavior and object sizes.
- **Policy mismatch:** The wrong policy can look fine in low traffic and fail under production skew.

### Python
```python
from collections import OrderedDict
from typing import Any


class LRUCache:
    """Small in-process LRU cache for hot config/data."""

    def __init__(self, capacity: int = 256) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")  # edge-case guard
        self.capacity = capacity
        self._data: OrderedDict[str, Any] = OrderedDict()

    def get(self, key: str) -> Any | None:
        if key not in self._data:
            return None
        self._data.move_to_end(key)  # mark as recently used
        return self._data[key]

    def set(self, key: str, value: Any) -> None:
        if key in self._data:
            self._data.move_to_end(key)
        self._data[key] = value
        if len(self._data) > self.capacity:
            self._data.popitem(last=False)  # evict least recently used


# Redis-side policy is configured via redis.conf: maxmemory 512mb; maxmemory-policy allkeys-lru
cache = LRUCache(capacity=128)
cache.set("feature:flags", {"beta": True})
print(cache.get("feature:flags"))
```

### TypeScript
```typescript
interface CacheEntry<V> {
  value: V;
  expiresAt: number;
}

export class LruCache<V> {
  private readonly data = new Map<string, CacheEntry<V>>();

  constructor(private readonly capacity: number, private readonly ttlMs: number) {
    if (capacity <= 0 || ttlMs <= 0) throw new Error("capacity and ttlMs must be positive"); // edge-case guard
  }

  get(key: string): V | undefined {
    const entry = this.data.get(key);
    if (!entry) return undefined;
    if (Date.now() > entry.expiresAt) {
      this.data.delete(key); // expire stale entry
      return undefined;
    }
    this.data.delete(key); // move to end (most recently used)
    this.data.set(key, entry);
    return entry.value;
  }

  set(key: string, value: V): void {
    if (this.data.has(key)) this.data.delete(key);
    this.data.set(key, { value, expiresAt: Date.now() + this.ttlMs });
    if (this.data.size > this.capacity) {
      const oldest = this.data.keys().next().value;
      if (oldest !== undefined) this.data.delete(oldest); // evict LRU
    }
  }
}
```

### Visual
![Cache Eviction Policies (LRU, LFU, ARC)](../assets/visuals/opt-016-cache-eviction-policies-lru-lfu-arc.png)

## 17. Multi-Tier Caching (L1 Local + L2 Distributed)

**Part:** Optimization · **Category:** Caching Strategies & Memory Management

Combining ultra-fast in-process memory (L1) for zero-network lookups with a shared Redis cluster (L2) for cross-instance consistency.

### Why it matters
A distributed cache removes database load, but every hit still pays a network round-trip. L1 in-process caching eliminates that hop for the hottest data, while L2 keeps multiple app instances reasonably consistent. This two-tier approach is effective for configuration, feature flags, and high-read reference data where microseconds matter.

### How it works
1. **Check L1 first:** Look up the key in process memory for the fastest possible hit.
2. **Fall back to L2:** On L1 miss, query Redis/shared cache.
3. **Populate L1:** Store the L2 result locally with a short TTL to limit staleness.
4. **Load from source on miss:** Query DB/service, then write to L2 and L1.
5. **Invalidate across instances:** Use pub/sub or versioned keys to expire L1 entries after writes.

### Trade-offs and pitfalls
- **L1 inconsistency:** Each process has its own memory; without invalidation, instances serve different values.
- **Memory duplication:** Hot objects are replicated per process, increasing total memory footprint.
- **Stampedes across tiers:** Misses can cascade L1 -> L2 -> DB; protect each tier.
- **Complex debugging:** Multi-tier behavior makes cache staleness harder to reason about and observe.

### Python
```python
import json
import time
from typing import Any

import redis
from sqlalchemy import text
from sqlalchemy.orm import Session

r = redis.Redis.from_url("redis://localhost:6379/0", decode_responses=True)
_l1: dict[str, tuple[float, dict[str, Any]]] = {}  # key -> (expires_at, value)


def get_config(session: Session, config_key: str) -> dict[str, Any]:
    if not config_key:
        raise ValueError("config_key required")  # edge-case guard

    now = time.time()
    entry = _l1.get(config_key)
    if entry and entry[0] > now:
        return entry[1]  # L1 hit

    l2_key = f"cfg:{config_key}"
    cached = r.get(l2_key)
    if cached:
        value = json.loads(cached)
        _l1[config_key] = (now + 15, value)  # short L1 TTL limits staleness
        return value

    row = session.execute(
        text("SELECT value FROM app_config WHERE key = :k"), {"k": config_key}
    ).mappings().first()
    if row is None:
        raise LookupError("config not found")
    value = json.loads(row["value"])
    r.setex(l2_key, 300, json.dumps(value))  # L2 shared cache
    _l1[config_key] = (now + 15, value)
    return value
```

### TypeScript
```typescript
import { Redis } from "ioredis";
import { Pool } from "pg";

const redis = new Redis(process.env.REDIS_URL ?? "redis://localhost:6379");
const pool = new Pool({ connectionString: process.env.DATABASE_URL });
const l1 = new Map<string, { expiresAt: number; value: Record<string, unknown> }>();

export async function getConfig(configKey: string): Promise<Record<string, unknown>> {
  if (!configKey) throw new Error("configKey required"); // edge-case guard

  const now = Date.now();
  const local = l1.get(configKey);
  if (local && local.expiresAt > now) return local.value; // L1 hit

  const l2Key = `cfg:${configKey}`;
  const cached = await redis.get(l2Key);
  if (cached) {
    const value = JSON.parse(cached) as Record<string, unknown>;
    l1.set(configKey, { expiresAt: now + 15_000, value }); // short L1 TTL
    return value;
  }

  const { rows } = await pool.query<{ value: unknown }>("SELECT value FROM app_config WHERE key = $1", [configKey]);
  if (!rows[0]) throw new Error("config not found");
  const value = (typeof rows[0].value === "string" ? JSON.parse(rows[0].value) : rows[0].value) as Record<string, unknown>;
  await redis.set(l2Key, JSON.stringify(value), "EX", 300); // L2 shared
  l1.set(configKey, { expiresAt: now + 15_000, value });
  return value;
}
```

### Visual
![Multi-Tier Caching (L1 Local + L2 Distributed)](../assets/visuals/opt-017-multi-tier-caching-l1-local-l2-distributed.png)

## 18. Negative Caching (Caching Empty Results)

**Part:** Optimization · **Category:** Caching Strategies & Memory Management

Temporarily caching "not found" (404) responses so repeated requests for non-existent IDs do not hammer the database.

### Why it matters
Not-found lookups can be just as expensive as found lookups, and abusive or buggy clients often request nonexistent keys repeatedly. Without negative caching, every miss hits the database, wasting capacity and creating an easy amplification vector. Caching empty results protects the database and stabilizes latency for invalid or stale identifiers.

### How it works
1. **Define sentinel value:** Store a distinct marker (e.g., `__null__`) or structured "not found" record in cache.
2. **Cache misses with short TTL:** On DB miss, write the sentinel with a shorter TTL than positive entries.
3. **Check sentinel on read:** If sentinel is found, return not-found immediately without DB query.
4. **Invalidate on create:** When the resource is later created, delete the negative cache key.
5. **Monitor negative hit rate:** High rates may indicate client bugs, broken links, or probing attacks.

### Trade-offs and pitfalls
- **Stale negatives:** A newly created resource may appear missing until negative TTL expires; invalidate on writes.
- **Cache pollution:** Randomized ID probes can fill cache with negative entries; use bounded TTLs and monitoring.
- **Sentinel collisions:** Poorly chosen sentinels can conflict with real values; use explicit wrappers.
- **Masking bugs:** Aggressive negative caching can hide data ingestion or replication issues.

### Python
```python
import json

import redis
from sqlalchemy import text
from sqlalchemy.orm import Session

r = redis.Redis.from_url("redis://localhost:6379/0", decode_responses=True)
NEGATIVE = "__not_found__"


def get_article(session: Session, article_id: int) -> dict | None:
    if article_id <= 0:
        raise ValueError("article_id must be positive")  # edge-case guard

    key = f"article:{article_id}"
    cached = r.get(key)
    if cached == NEGATIVE:
        return None  # negative cache hit: skip DB
    if cached:
        return json.loads(cached)

    row = session.execute(
        text("SELECT id, title, body FROM articles WHERE id = :id"),
        {"id": article_id},
    ).mappings().first()
    if row is None:
        r.setex(key, 30, NEGATIVE)  # short TTL for negative cache
        return None

    payload = dict(row)
    r.setex(key, 300, json.dumps(payload))
    return payload
```

### TypeScript
```typescript
import { Redis } from "ioredis";
import { Pool } from "pg";

const redis = new Redis(process.env.REDIS_URL ?? "redis://localhost:6379");
const pool = new Pool({ connectionString: process.env.DATABASE_URL });
const NEGATIVE = "__not_found__";

interface Article {
  id: number;
  title: string;
  body: string;
}

export async function getArticle(articleId: number): Promise<Article | null> {
  if (articleId <= 0) throw new Error("articleId must be positive"); // edge-case guard

  const key = `article:${articleId}`;
  const cached = await redis.get(key);
  if (cached === NEGATIVE) return null; // negative cache hit
  if (cached) return JSON.parse(cached) as Article;

  const { rows } = await pool.query<Article>("SELECT id, title, body FROM articles WHERE id = $1", [articleId]);
  if (!rows[0]) {
    await redis.set(key, NEGATIVE, "EX", 30); // cache miss result briefly
    return null;
  }

  await redis.set(key, JSON.stringify(rows[0]), "EX", 300);
  return rows[0];
}
```

### Visual
![Negative Caching (Caching Empty Results)](../assets/visuals/opt-018-negative-caching-caching-empty-results.png)

## 19. Cache Warming (Pre-population)

**Part:** Optimization · **Category:** Caching Strategies & Memory Management

Proactively loading high-traffic data into the cache right after deployments or restarts to prevent initial latency spikes.

### Why it matters
Cold caches cause a thundering herd of misses right when a service is most vulnerable: after deploy, restart, or failover. Users experience slow requests, and downstream databases absorb a sudden burst of load. Cache warming smooths this transition by populating known-hot keys before or immediately as traffic arrives.

### How it works
1. **Identify hot keys:** Use analytics, access logs, or previous top-N queries to determine what to warm.
2. **Precompute payloads:** Fetch data from the source of truth in controlled batches.
3. **Populate cache before traffic:** Run warming during deploy hooks, startup tasks, or shadow traffic windows.
4. **Bound warming work:** Rate-limit and batch warming jobs to avoid overloading the database.
5. **Verify hit rates:** Monitor cache hit ratio after deploy to confirm warming effectiveness.

### Trade-offs and pitfalls
- **Warming wrong data:** Preloading cold keys wastes memory and startup time; base lists on real traffic.
- **Startup delay:** Aggressive warming can slow deployments or readiness; cap scope and run asynchronously when possible.
- **Staleness window:** Warmed data can be stale immediately if source changed during deploy.
- **Operational coupling:** Warming jobs must evolve with key formats and query changes.

### Python
```python
import json
import logging

import redis
from sqlalchemy import text
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)
r = redis.Redis.from_url("redis://localhost:6379/0", decode_responses=True)


def warm_top_products(session: Session, limit: int = 100) -> int:
    if limit <= 0 or limit > 500:
        raise ValueError("limit must be between 1 and 500")  # edge-case guard

    rows = session.execute(
        text("SELECT id, name, price_cents FROM products ORDER BY sales_rank LIMIT :lim"),
        {"lim": limit},
    ).mappings().all()

    warmed = 0
    for row in rows:
        payload = dict(row)
        r.setex(f"product:{payload['id']}", 600, json.dumps(payload))  # pre-populate hot keys
        warmed += 1

    if warmed == 0:
        log.warning("cache warming loaded zero products")  # edge-case visibility
    return warmed
```

### TypeScript
```typescript
import { Redis } from "ioredis";
import { Pool } from "pg";

const redis = new Redis(process.env.REDIS_URL ?? "redis://localhost:6379");
const pool = new Pool({ connectionString: process.env.DATABASE_URL });

interface Product {
  id: number;
  name: string;
  price_cents: number;
}

export async function warmTopProducts(limit = 100): Promise<number> {
  if (!Number.isInteger(limit) || limit <= 0 || limit > 500) {
    throw new Error("limit must be between 1 and 500"); // edge-case guard
  }

  const { rows } = await pool.query<Product>(
    "SELECT id, name, price_cents FROM products ORDER BY sales_rank LIMIT $1",
    [limit],
  );

  // Use pipeline to reduce round-trips during warming.
  const pipe = redis.pipeline();
  for (const row of rows) {
    pipe.set(`product:${row.id}`, JSON.stringify(row), "EX", 600);
  }
  if (rows.length > 0) await pipe.exec();
  return rows.length;
}
```

### Visual
![Cache Warming (Pre-population)](../assets/visuals/opt-019-cache-warming-pre-population.png)

## 20. Bloom Filters

**Part:** Optimization · **Category:** Caching Strategies & Memory Management

Using a compact probabilistic data structure in memory to instantly rule out keys that definitely do not exist before querying disk or databases.

### Why it matters
When many requests ask for keys that do not exist, caches and databases waste work confirming absence. A Bloom filter provides a fast in-memory "possibly exists / definitely not" check that can eliminate most negative lookups. This is especially useful for preventing cache penetration, protecting storage systems, and pre-filtering expensive disk reads.

### How it works
1. **Allocate filter:** Choose expected element count and acceptable false-positive rate to size bit array and hash count.
2. **Add known keys:** Hash each key several times and set corresponding bits.
3. **Check before lookup:** If any bit is unset, the key definitely does not exist; skip DB.
4. **Handle possible positives:** If all bits are set, query the authoritative store because it may be a false positive.
5. **Rebuild periodically:** Recreate filters as data changes; standard Bloom filters do not support safe deletes.

### Trade-offs and pitfalls
- **False positives:** Bloom filters can say "maybe" for missing keys; they never give false negatives if built correctly.
- **No deletions:** Standard Bloom filters cannot remove elements; use counting Bloom filters if deletes are required.
- **Sizing mistakes:** Underestimating cardinality raises false-positive rates and erodes benefits.
- **Rebuild complexity:** Keeping the filter in sync with source-of-truth writes requires careful lifecycle management.

### Python
```python
import math
import mmh3  # MurmurHash3, fast non-crypto hash
from bitarray import bitarray


class BloomFilter:
    def __init__(self, expected_items: int, false_positive_rate: float = 0.01) -> None:
        if expected_items <= 0 or not (0 < false_positive_rate < 1):
            raise ValueError("invalid bloom filter parameters")  # edge-case guard
        # Optimal size and hash count from standard Bloom filter formulas.
        m = -int(expected_items * math.log(false_positive_rate) / (math.log(2) ** 2))
        k = max(1, int((m / expected_items) * math.log(2)))
        self.size = m
        self.hashes = k
        self.bits = bitarray(m)
        self.bits.setall(0)

    def add(self, key: str) -> None:
        for i in range(self.hashes):
            self.bits[mmh3.hash(key, i) % self.size] = 1

    def might_contain(self, key: str) -> bool:
        return all(self.bits[mmh3.hash(key, i) % self.size] for i in range(self.hashes))


bf = BloomFilter(expected_items=100_000)
bf.add("user:42")
assert bf.might_contain("user:42") is True
```

### TypeScript
```typescript
import { createHash } from "node:crypto";

export class BloomFilter {
  private readonly bits: Uint8Array;
  private readonly size: number;
  private readonly hashes: number;

  constructor(expectedItems: number, falsePositiveRate = 0.01) {
    if (expectedItems <= 0 || falsePositiveRate <= 0 || falsePositiveRate >= 1) {
      throw new Error("invalid bloom filter parameters"); // edge-case guard
    }
    this.size = Math.ceil(-(expectedItems * Math.log(falsePositiveRate)) / Math.log(2) ** 2);
    this.hashes = Math.max(1, Math.round((this.size / expectedItems) * Math.log(2)));
    this.bits = new Uint8Array(Math.ceil(this.size / 8));
  }

  private indexes(key: string): number[] {
    const digest = createHash("sha256").update(key).digest(); // deterministic hash source
    return Array.from({ length: this.hashes }, (_, i) => digest.readUInt32BE(i * 4) % this.size);
  }

  add(key: string): void {
    for (const idx of this.indexes(key)) this.bits[Math.floor(idx / 8)] |= 1 << (idx % 8);
  }

  mightContain(key: string): boolean {
    return this.indexes(key).every((idx) => (this.bits[Math.floor(idx / 8)] & (1 << (idx % 8))) !== 0);
  }
}
```

### Visual
![Bloom Filters](../assets/visuals/opt-020-bloom-filters.png)

## 21. CDN Edge Caching & Cache-Control Headers

**Part:** Optimization · **Category:** Caching Strategies & Memory Management

Offloading cacheable API responses and static assets to geographically distributed edge servers using max-age, s-maxage, and stale-while-revalidate.

### Why it matters
Serving cacheable responses from origin on every request wastes latency budget and origin capacity. CDN edge caching moves responses closer to users and absorbs repeated traffic spikes before they reach backend services. Correct `Cache-Control` headers are the contract that makes this behavior predictable, safe, and debuggable.

### How it works
1. **Classify responses:** Identify which responses are public/cacheable vs private/user-specific.
2. **Set cache headers:** Use `Cache-Control` directives like `public, max-age=60, s-maxage=300, stale-while-revalidate=30`.
3. **Add validators:** Include `ETag` or `Last-Modified` for efficient revalidation.
4. **Vary correctly:** Use `Vary` only on headers that truly change representation to avoid cache fragmentation.
5. **Purge on updates:** Invalidate CDN objects/paths when content changes before TTL expires.

### Trade-offs and pitfalls
- **Accidental caching of private data:** Missing `private` or improper CDN rules can leak user-specific responses.
- **Cache fragmentation:** Overuse of `Vary` (or `Vary: *`) destroys hit rates.
- **Stale content:** Long TTLs improve performance but delay updates unless purging is reliable.
- **Debug difficulty:** Multi-layer caching (browser, CDN, origin) complicates tracing freshness issues.

### Python
```python
from fastapi import FastAPI, Response
from pydantic import BaseModel

app = FastAPI()


class Product(BaseModel):
    id: int
    name: str
    price_cents: int


@app.get("/products/{product_id}")
def get_product(product_id: int, response: Response) -> Product:
    if product_id <= 0:
        response.status_code = 400
        return Product(id=0, name="invalid", price_cents=0)  # edge-case guard

    product = Product(id=product_id, name="Coffee Mug", price_cents=1299)
    # CDN can cache for 5 min; browsers for 1 min; serve stale for 30s while revalidating.
    response.headers["Cache-Control"] = "public, max-age=60, s-maxage=300, stale-while-revalidate=30"
    response.headers["ETag"] = f'W/"product-{product.id}-v1"'  # validator for revalidation
    return product
```

### TypeScript
```typescript
import express, { Request, Response } from "express";

const app = express();

app.get("/products/:id", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  if (!Number.isInteger(id) || id <= 0) {
    return res.status(400).json({ error: "invalid id" }); // edge-case guard
  }

  const product = { id, name: "Coffee Mug", price_cents: 1299 };
  const etag = `W/"product-${id}-v1"`;

  // Allow CDN edge caching and brief stale serving during revalidation.
  res.setHeader("Cache-Control", "public, max-age=60, s-maxage=300, stale-while-revalidate=30");
  res.setHeader("ETag", etag);
  if (req.headers["if-none-match"] === etag) {
    return res.status(304).end(); // validator match: no body transfer
  }
  return res.json(product);
});
```

### Visual
![CDN Edge Caching & Cache-Control Headers](../assets/visuals/opt-021-cdn-edge-caching-cache-control-headers.png)

## 22. Stale-While-Revalidate (SWR)

**Part:** Optimization · **Category:** Caching Strategies & Memory Management

Serving slightly expired cached data immediately for instant speed while refreshing the cache asynchronously in the background.

### Why it matters
Strict cache expiration causes latency spikes at the moment popular keys expire, because users wait for recomputation. SWR keeps responses fast by serving recently stale data while a background refresh updates the cache. For many read-heavy workloads, slightly stale data is an acceptable trade for consistent low latency and reduced origin load.

### How it works
1. **Store value with timestamps:** Save both soft TTL (fresh window) and hard TTL (max stale window).
2. **Serve fresh on hit:** If within soft TTL, return immediately.
3. **Serve stale and refresh:** If between soft and hard TTL, return stale value and trigger async revalidation.
4. **Recompute once:** Use singleflight/lock so only one worker refreshes the key.
5. **Expire hard-stale data:** After hard TTL, treat as miss and fetch synchronously.

### Trade-offs and pitfalls
- **Staleness tolerance required:** Not suitable for strongly consistent data like balances or permissions.
- **Refresh failures:** If background refresh keeps failing, stale data may persist until hard expiry.
- **Hidden complexity:** Requires metadata, background execution, and deduplication to behave correctly.
- **Inconsistent user experience:** Different users may see slightly different data during refresh windows.

### Python
```python
import json
import time
from typing import Any

import redis
from sqlalchemy import text
from sqlalchemy.orm import Session

r = redis.Redis.from_url("redis://localhost:6379/0", decode_responses=True)


def get_product_swr(session: Session, product_id: int) -> dict[str, Any]:
    if product_id <= 0:
        raise ValueError("product_id must be positive")  # edge-case guard

    key = f"product:swr:{product_id}"
    cached = r.get(key)
    now = time.time()
    if cached:
        entry = json.loads(cached)
        if now < entry["soft_exp"]:
            return entry["value"]  # fresh
        if now < entry["hard_exp"]:
            # Serve stale immediately; refresh synchronously here for simplicity.
            # In production, enqueue async refresh with singleflight.
            pass
        else:
            cached = None

    row = session.execute(
        text("SELECT id, name, price_cents FROM products WHERE id = :id"),
        {"id": product_id},
    ).mappings().first()
    if row is None:
        raise LookupError("product not found")

    value = dict(row)
    entry = {"value": value, "soft_exp": now + 60, "hard_exp": now + 300}
    r.setex(key, 300, json.dumps(entry))  # hard TTL controls max staleness
    return value
```

### TypeScript
```typescript
import { Redis } from "ioredis";
import { Pool } from "pg";

const redis = new Redis(process.env.REDIS_URL ?? "redis://localhost:6379");
const pool = new Pool({ connectionString: process.env.DATABASE_URL });

interface SwrEntry<T> { value: T; softExp: number; hardExp: number }

export async function getProductSWR(productId: number): Promise<Record<string, unknown>> {
  if (productId <= 0) throw new Error("productId must be positive"); // edge-case guard

  const key = `product:swr:${productId}`;
  const cached = await redis.get(key);
  const now = Date.now();
  if (cached) {
    const entry = JSON.parse(cached) as SwrEntry<Record<string, unknown>>;
    if (now < entry.softExp) return entry.value; // fresh
    if (now < entry.hardExp) {
      void refresh(productId, key).catch(() => {/* background refresh failure logged in real systems */});
      return entry.value; // stale-while-revalidate
    }
  }

  return refresh(productId, key);
}

async function refresh(productId: number, key: string): Promise<Record<string, unknown>> {
  const { rows } = await pool.query("SELECT id, name, price_cents FROM products WHERE id = $1", [productId]);
  if (!rows[0]) throw new Error("product not found");
  const entry: SwrEntry<Record<string, unknown>> = { value: rows[0], softExp: Date.now() + 60_000, hardExp: Date.now() + 300_000 };
  await redis.set(key, JSON.stringify(entry), "EX", 300);
  return rows[0] as Record<string, unknown>;
}
```

### Visual
![Stale-While-Revalidate (SWR)](../assets/visuals/opt-022-stale-while-revalidate-swr.png)

## 23. HTTP/2 & HTTP/3 Multiplexing

**Part:** Optimization · **Category:** Network, Payload & API Optimization

Sending multiple API requests and responses concurrently over a single connection to eliminate head-of-line blocking and TCP handshake delays.

### Why it matters
Modern clients issue many parallel requests for APIs, assets, and streams. HTTP/1.1 suffers from connection limits and head-of-line blocking, forcing wasteful connection churn. HTTP/2 multiplexes streams over one connection, and HTTP/3 (QUIC) reduces transport-level blocking and handshake latency further, improving page loads and API responsiveness especially on lossy or high-latency networks.

### How it works
1. **Enable modern protocols:** Configure the load balancer or reverse proxy to negotiate HTTP/2 and HTTP/3 via ALPN.
2. **Reuse single connections:** Allow clients to multiplex multiple streams concurrently on one connection.
3. **Tune stream limits:** Configure max concurrent streams and flow-control windows to match workload.
4. **Monitor protocol negotiation:** Track actual protocol usage; some clients/networks fall back to HTTP/1.1.
5. **Keep origins healthy:** Multiplexing increases concurrency on fewer connections, so backend timeouts and limits must be tuned.

### Trade-offs and pitfalls
- **TCP head-of-line in HTTP/2:** A single lost TCP packet can stall all multiplexed streams; HTTP/3 mitigates this with QUIC.
- **Operational complexity:** HTTP/3 requires UDP support, firewall tuning, and observability updates.
- **Backend mismatch:** If the proxy-to-origin hop remains HTTP/1.1, benefits may be limited to the edge.
- **Debugging changes:** Stream multiplexing changes connection behavior; old assumptions in logging and rate limits may break.

### Python
```python
# HTTP/2/HTTP/3 are transport features negotiated by the server/proxy.
# This FastAPI app is protocol-agnostic; run behind a proxy like Caddy/Nginx/Envoy.
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="Catalog API")


class Item(BaseModel):
    id: int
    name: str


@app.get("/items/{item_id}", response_model=Item)
async def get_item(item_id: int) -> Item:
    if item_id <= 0:
        raise ValueError("item_id must be positive")  # edge-case guard surfaced by handler
    return Item(id=item_id, name=f"Item {item_id}")


# Example run (HTTP/2 via hypercorn with TLS certs):
# hypercorn app:app --bind 0.0.0.0:8443 --certfile cert.pem --keyfile key.pem
# Verify: curl --http2 -I https://localhost:8443/items/1
```

### TypeScript
```typescript
import http2 from "node:http2";
import fs from "node:fs";

// HTTP/2 server multiplexes multiple streams over one TLS connection.
const server = http2.createSecureServer({
  key: fs.readFileSync("key.pem"),
  cert: fs.readFileSync("cert.pem"),
  allowHTTP1: true, // fallback for clients without h2
});

server.on("stream", (stream, headers) => {
  const path = headers[":path"] ?? "/";
  if (!path.startsWith("/items/")) {
    stream.respond({ ":status": 404, "content-type": "application/json" });
    stream.end(JSON.stringify({ error: "not found" }));
    return; // edge-case: unknown route
  }

  const id = Number(path.split("/").pop());
  if (!Number.isInteger(id) || id <= 0) {
    stream.respond({ ":status": 400, "content-type": "application/json" });
    stream.end(JSON.stringify({ error: "invalid id" }));
    return;
  }

  stream.respond({ ":status": 200, "content-type": "application/json" });
  stream.end(JSON.stringify({ id, name: `Item ${id}` }));
});

server.listen(8443);
```

### Visual
![HTTP/2 & HTTP/3 Multiplexing](../assets/visuals/opt-023-http-2-http-3-multiplexing.png)

## 24. Keep-Alive & Persistent Connections

**Part:** Optimization · **Category:** Network, Payload & API Optimization

Reusing open TCP and TLS connections across multiple HTTP requests instead of paying connection setup latency on every call.

### Why it matters
TCP handshakes and TLS negotiations add measurable latency, CPU cost, and network round-trips. For service-to-service calls, that overhead can dominate when payloads are small. Persistent connections amortize setup cost across many requests, improving throughput and tail latency while reducing socket churn.

### How it works
1. **Enable keep-alive:** Configure HTTP clients/servers to reuse connections (`Connection: keep-alive` in HTTP/1.1 is default).
2. **Pool connections:** Use client connection pools with sensible max size and idle timeouts.
3. **Align timeouts:** Ensure server idle timeout is slightly higher than client to avoid race conditions.
4. **Monitor connection reuse:** Track handshake rates, connection counts, and request-per-connection metrics.
5. **Tune for workload:** Adjust pool sizes based on concurrency, upstream limits, and latency.

### Trade-offs and pitfalls
- **Idle resource use:** Too many kept-alive connections consume memory and file descriptors.
- **Timeout mismatch:** If server closes idle connections first, clients hit sporadic connection reset errors.
- **Load balancing stickiness:** Long-lived connections can reduce balancing agility across scaling events.
- **Stale connections:** Half-open or silently dropped connections need health checks and retry logic.

### Python
```python
import httpx
from tenacity import retry, stop_after_attempt, wait_fixed

# Reuse a single client/session to keep connections alive across requests.
_client = httpx.Client(
    base_url="https://api.internal.example",
    timeout=5.0,
    limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
)


@retry(stop=stop_after_attempt(2), wait=wait_fixed(0.2))
def fetch_user(user_id: int) -> dict:
    if user_id <= 0:
        raise ValueError("user_id must be positive")  # edge-case guard

    resp = _client.get(f"/users/{user_id}")
    resp.raise_for_status()
    return resp.json()


def close_client() -> None:
    _client.close()  # release pooled sockets on shutdown
```

### TypeScript
```typescript
import { Agent, fetch } from "undici";

// Keep-alive agent reuses sockets for many HTTP calls.
const agent = new Agent({
  connections: 20, // max concurrent sockets per origin
  keepAliveTimeout: 30_000,
  keepAliveMaxTimeout: 60_000,
});

export async function fetchUser(userId: number): Promise<Record<string, unknown>> {
  if (userId <= 0) throw new Error("userId must be positive"); // edge-case guard

  const res = await fetch(`https://api.internal.example/users/${userId}`, {
    dispatcher: agent,
    headers: { "accept": "application/json" },
  });
  if (!res.ok) {
    throw new Error(`upstream error: ${res.status}`); // edge-case: non-2xx
  }
  return (await res.json()) as Record<string, unknown>;
}

export async function shutdown(): Promise<void> {
  await agent.close(); // graceful cleanup of pooled connections
}
```

### Visual
![Keep-Alive & Persistent Connections](../assets/visuals/opt-024-keep-alive-persistent-connections.png)

## 25. Response Compression (Brotli & Gzip)

**Part:** Optimization · **Category:** Network, Payload & API Optimization

Compressing text-based payloads (JSON, HTML, XML) on the fly to shrink payload sizes by 70–85% over the wire.

### Why it matters
Large JSON responses consume bandwidth and increase transfer time, especially on mobile or high-latency networks. Compression trades a small amount of CPU for significant reductions in payload size, often improving end-to-end latency. For text-heavy APIs, enabling Brotli or Gzip is one of the simplest high-impact optimizations.

### How it works
1. **Negotiate encoding:** Client sends `Accept-Encoding: br, gzip`; server selects a supported algorithm.
2. **Compress eligible responses:** Apply compression to text-based payloads above a size threshold.
3. **Set headers:** Return `Content-Encoding` and `Vary: Accept-Encoding` so caches key correctly.
4. **Avoid double compression:** Skip already-compressed formats like JPEG, PNG, or zipped files.
5. **Tune levels:** Balance CPU cost vs compression ratio; Brotli often compresses better, Gzip is widely supported.

### Trade-offs and pitfalls
- **CPU overhead:** High compression levels can increase server CPU usage under load.
- **Small payload penalty:** Compressing tiny responses can add overhead with little benefit; set a minimum size.
- **Cache correctness:** Missing `Vary: Accept-Encoding` can serve wrong encoding to clients.
- **Security considerations:** Compression on responses containing secrets and attacker-controlled data can interact with side-channel attacks in browser contexts; evaluate carefully.

### Python
```python
from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import ORJSONResponse

app = FastAPI(default_response_class=ORJSONResponse)
# Compress responses >= 500 bytes; smaller payloads often not worth CPU.
app.add_middleware(GZipMiddleware, minimum_size=500)


@app.get("/reports/summary")
def report_summary() -> dict:
    items = [{"id": i, "status": "ok", "score": i * 3} for i in range(200)]
    if not items:
        return {"items": [], "count": 0}  # edge-case: empty report
    # FastAPI/GZipMiddleware handles Content-Encoding and negotiation.
    return {"items": items, "count": len(items)}
```

### TypeScript
```typescript
import express, { Request, Response } from "express";
import compression from "compression";

const app = express();

// compression() negotiates gzip/br (via Node zlib) based on Accept-Encoding.
app.use(compression({
  threshold: 500, // skip tiny payloads
  filter: (req: Request, res: Response) => {
    if (req.headers["x-no-compression"]) return false; // explicit opt-out
    return compression.filter(req, res);
  },
}));

app.get("/reports/summary", (_req: Request, res: Response) => {
  const items = Array.from({ length: 200 }, (_, i) => ({ id: i, status: "ok", score: i * 3 }));
  if (items.length === 0) return res.json({ items: [], count: 0 }); // edge-case guard
  return res.json({ items, count: items.length });
});
```

### Visual
![Response Compression (Brotli & Gzip)](../assets/visuals/opt-025-response-compression-brotli-gzip.png)
## 26. Binary Serialization (Protobuf, MessagePack, Avro)

**Part:** Optimization · **Category:** Network, Payload & API Optimization

Replacing verbose text formats like JSON with compact binary formats for faster parsing and smaller network packets between services.

### Why it matters
JSON is readable and ubiquitous, but its verbosity and text parsing cost add up in high-throughput internal service communication. Binary formats like Protobuf or MessagePack reduce payload size and serialization/deserialization CPU, improving latency and throughput. For internal APIs, event streams, and mobile backends, this can materially cut infrastructure cost.

### How it works
1. **Choose a format:** Use Protobuf/Avro for schema-driven contracts, MessagePack for schema-light compactness.
2. **Define schemas/contracts:** Model messages explicitly; version fields carefully for backward compatibility.
3. **Generate or integrate codecs:** Use code generation (Protobuf) or runtime codecs (MessagePack).
4. **Negotiate content type:** Use `Content-Type`/`Accept` headers such as `application/x-protobuf` or `application/msgpack`.
5. **Benchmark end-to-end:** Measure payload size, encode/decode CPU, and latency under realistic loads.

### Trade-offs and pitfalls
- **Debuggability loss:** Binary payloads are not human-readable; require tooling for inspection.
- **Schema evolution complexity:** Poorly managed field changes can break consumers; follow compatibility rules.
- **Ecosystem mismatch:** Public/browser-facing APIs may still benefit from JSON for simplicity and tooling.
- **Operational overhead:** Schema registries, codegen, and versioning discipline add process cost.

### Python
```python
import msgpack
from fastapi import FastAPI, HTTPException, Request, Response

app = FastAPI()


@app.post("/internal/orders/summary")
async def order_summary(request: Request) -> Response:
    if request.headers.get("content-type") != "application/msgpack":
        raise HTTPException(status_code=415, detail="use application/msgpack")  # edge-case guard

    body = await request.body()
    try:
        payload = msgpack.unpackb(body, raw=False)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="invalid msgpack") from exc

    order_ids = payload.get("order_ids", [])
    if not isinstance(order_ids, list) or len(order_ids) > 1000:
        raise HTTPException(status_code=400, detail="order_ids must be a list <= 1000")

    # Compact binary response avoids JSON overhead on internal hot path.
    result = {"count": len(order_ids), "status": "ok"}
    return Response(content=msgpack.packb(result, use_bin_type=True), media_type="application/msgpack")
```

### TypeScript
```typescript
import express, { Request, Response } from "express";
import { encode, decode } from "@msgpack/msgpack";
import { z } from "zod";

const app = express();
app.use(express.raw({ type: "application/msgpack", limit: "1mb" }));

const schema = z.object({ orderIds: z.array(z.number().int().positive()).max(1000) });

app.post("/internal/orders/summary", (req: Request, res: Response) => {
  if (req.headers["content-type"] !== "application/msgpack") {
    return res.status(415).json({ error: "use application/msgpack" }); // edge-case guard
  }

  let payload: unknown;
  try {
    payload = decode(req.body as Buffer);
  } catch {
    return res.status(400).json({ error: "invalid msgpack" });
  }

  const parsed = schema.safeParse(payload);
  if (!parsed.success) return res.status(400).json({ error: parsed.error.flatten() });

  // Binary response is smaller/faster for internal service-to-service calls.
  const body = encode({ count: parsed.data.orderIds.length, status: "ok" });
  res.type("application/msgpack").send(Buffer.from(body));
});
```

### Visual
![Binary Serialization (Protobuf, MessagePack, Avro)](../assets/visuals/opt-026-binary-serialization-protobuf-messagepack-avro.png)

## 27. Conditional Requests (ETags & Last-Modified)

**Part:** Optimization · **Category:** Network, Payload & API Optimization

Returning an empty 304 Not Modified status when client-cached data hasn't changed, saving bandwidth and serialization work.

### Why it matters
Many API consumers poll resources that change infrequently. Sending the full payload every time wastes bandwidth, CPU, and client processing. Conditional requests let servers respond with `304 Not Modified` when content is unchanged, making repeated reads cheap while preserving correctness.

### How it works
1. **Generate validator:** Produce a strong/weak `ETag` or `Last-Modified` timestamp from resource version/content.
2. **Send validator on response:** Include `ETag` and/or `Last-Modified` headers with `200` responses.
3. **Client revalidates:** Client sends `If-None-Match` or `If-Modified-Since` on subsequent requests.
4. **Compare validators:** If unchanged, return `304` with no body; otherwise return `200` with new payload.
5. **Handle writes:** Update validators on every resource change.

### Trade-offs and pitfalls
- **Validator quality:** Weak ETags or coarse timestamps can cause unnecessary 200s or incorrect 304s.
- **Computation cost:** Generating ETags from full payload hashes may be expensive; prefer version fields when possible.
- **Proxy/CDN behavior:** Ensure caches forward and respect validator headers correctly.
- **Partial correctness:** `304` saves transfer but server still does lookup/validation work; combine with caching for bigger wins.

### Python
```python
import hashlib
import json

from fastapi import FastAPI, Header, HTTPException, Response

app = FastAPI()
_FAKE_DB = {1: {"id": 1, "name": "Widget", "price_cents": 999, "version": 3}}


@app.get("/products/{product_id}")
def get_product(product_id: int, if_none_match: str | None = Header(default=None)) -> Response:
    product = _FAKE_DB.get(product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="not found")  # edge-case guard

    # Version-based ETag avoids hashing full payload on every request.
    etag = f'W/"product-{product["id"]}-v{product["version"]}"'
    if if_none_match == etag:
        return Response(status_code=304, headers={"ETag": etag})  # no body transfer

    body = json.dumps(product)
    return Response(content=body, media_type="application/json", headers={"ETag": etag})
```

### TypeScript
```typescript
import express, { Request, Response } from "express";
import crypto from "node:crypto";

const app = express();
const db = new Map<number, { id: number; name: string; priceCents: number; version: number }>([
  [1, { id: 1, name: "Widget", priceCents: 999, version: 3 }],
]);

app.get("/products/:id", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const product = db.get(id);
  if (!product) return res.status(404).json({ error: "not found" }); // edge-case guard

  // Stable version-based ETag is cheap and reliable.
  const etag = `W/"product-${product.id}-v${product.version}"`;
  if (req.headers["if-none-match"] === etag) {
    return res.status(304).setHeader("ETag", etag).end();
  }

  res.setHeader("ETag", etag);
  return res.json(product);
});
```

### Visual
![Conditional Requests (ETags & Last-Modified)](../assets/visuals/opt-027-conditional-requests-etags-last-modified.png)

## 28. Field Filtering & Sparse Fieldsets

**Part:** Optimization · **Category:** Network, Payload & API Optimization

Allowing API consumers to specify which JSON fields they want returned (e.g., ?fields=id,name) to trim payload size.

### Why it matters
Different clients need different slices of the same resource. Returning full objects wastes bandwidth and serialization time, especially for mobile clients or large nested payloads. Sparse fieldsets let consumers request only what they need, reducing response size and often avoiding expensive joins or computed fields.

### How it works
1. **Define allowed fields:** Publish a whitelist of selectable fields per resource.
2. **Parse fields parameter:** Accept `?fields=id,name` and validate against the whitelist.
3. **Project data:** Select only requested columns/attributes from storage and serializers.
4. **Return stable defaults:** When no fields are specified, return a sensible default representation.
5. **Document behavior:** Clarify unknown fields handling and interaction with includes/expansions.

### Trade-offs and pitfalls
- **Cache fragmentation:** Many field combinations reduce cache hit rates; normalize or limit combinations.
- **Overly complex APIs:** Too-flexible field selection increases implementation and testing burden.
- **Security exposure risk:** Never allow selecting internal/sensitive fields not intended for clients.
- **N+1 surprises:** Field-driven lazy loading can trigger unexpected queries; resolve projections explicitly.

### Python
```python
from fastapi import FastAPI, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from .db import SessionLocal

app = FastAPI()
ALLOWED = {"id", "name", "email", "created_at"}


@app.get("/users/{user_id}")
def get_user(user_id: int, fields: str = Query("id,name,email")) -> dict:
    requested = [f.strip() for f in fields.split(",") if f.strip()]
    if not requested or any(f not in ALLOWED for f in requested):
        raise HTTPException(status_code=400, detail=f"fields must be subset of {sorted(ALLOWED)}")
    if user_id <= 0:
        raise HTTPException(status_code=400, detail="invalid user_id")  # edge-case guard

    cols = ", ".join(requested)  # safe: whitelist-validated identifiers only
    with SessionLocal() as session:  # type: Session
        row = session.execute(text(f"SELECT {cols} FROM users WHERE id = :id"), {"id": user_id}).mappings().first()
        if row is None:
            raise HTTPException(status_code=404, detail="not found")
        return dict(row)
```

### TypeScript
```typescript
import express, { Request, Response } from "express";
import { Pool } from "pg";
import { z } from "zod";

const app = express();
const pool = new Pool({ connectionString: process.env.DATABASE_URL });
const ALLOWED = ["id", "name", "email", "created_at"] as const;
const allowedSet = new Set<string>(ALLOWED);

app.get("/users/:id", async (req: Request, res: Response) => {
  const id = Number(req.params.id);
  if (!Number.isInteger(id) || id <= 0) return res.status(400).json({ error: "invalid id" }); // edge-case guard

  const fieldsParam = typeof req.query.fields === "string" ? req.query.fields : "id,name,email";
  const fields = fieldsParam.split(",").map((f) => f.trim()).filter(Boolean);
  if (fields.length === 0 || fields.some((f) => !allowedSet.has(f))) {
    return res.status(400).json({ error: `fields must be subset of ${ALLOWED.join(",")}` });
  }

  const cols = fields.join(", "); // safe after whitelist validation
  const { rows } = await pool.query(`SELECT ${cols} FROM users WHERE id = $1`, [id]);
  if (!rows[0]) return res.status(404).json({ error: "not found" });
  return res.json(rows[0]);
});
```

### Visual
![Field Filtering & Sparse Fieldsets](../assets/visuals/opt-028-field-filtering-sparse-fieldsets.png)

## 29. Request Coalescing & DataLoader Pattern

**Part:** Optimization · **Category:** Network, Payload & API Optimization

Batching multiple individual resource lookups triggered within the same event loop tick into a single backend query.

### Why it matters
In GraphQL resolvers or modular service code, many functions independently request the same type of resource by ID. Without batching, this creates N+1 network or database calls. DataLoader-style coalescing groups these lookups into one batched query per tick, reducing round-trips and improving tail latency under nested workloads.

### How it works
1. **Collect keys in a tick:** Buffer requested IDs during the current event loop tick.
2. **Dispatch batch:** Execute one bulk query (`WHERE id IN (...)`) for all collected keys.
3. **Preserve ordering:** Map results back to the original request order.
4. **Cache per request:** Memoize loaded objects within a request to avoid duplicate loads.
5. **Handle missing keys:** Return `null`/error per key as appropriate, without failing the whole batch.

### Trade-offs and pitfalls
- **Batch size limits:** Very large `IN` clauses can be inefficient; chunk batches.
- **Per-request scope:** DataLoader caches should usually be request-scoped to avoid stale cross-request data.
- **Error mapping:** One bad key or query failure needs clear per-item handling semantics.
- **Hidden latency:** Batching adds a tiny scheduling delay (tick boundary) but usually saves far more in round-trips.

### Python
```python
from collections import defaultdict
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import User


async def batch_load_users(session: Session, user_ids: Iterable[int]) -> list[dict | None]:
    ids = list(dict.fromkeys(user_ids))  # dedupe, preserve order intent
    if not ids:
        return []
    if any(uid <= 0 for uid in ids):
        raise ValueError("user ids must be positive")  # edge-case guard

    # Single batched query replaces N individual selects.
    rows = session.execute(select(User).where(User.id.in_(ids))).scalars().all()
    by_id = {u.id: {"id": u.id, "name": u.name, "email": u.email} for u in rows}
    return [by_id.get(uid) for uid in user_ids]  # preserve caller order, None for missing


# In GraphQL/async frameworks, a DataLoader would collect ids per tick and call batch_load_users once.
```

### TypeScript
```typescript
import DataLoader from "dataloader";
import { Pool } from "pg";

interface User {
  id: number;
  name: string;
  email: string;
}

const pool = new Pool({ connectionString: process.env.DATABASE_URL });

// Batch function: one query per tick for many .load(id) calls.
export function createUserLoader(): DataLoader<number, User | null> {
  return new DataLoader<number, User | null>(async (ids) => {
    if (ids.some((id) => id <= 0)) throw new Error("user ids must be positive"); // edge-case guard

    const { rows } = await pool.query<User>(
      "SELECT id, name, email FROM users WHERE id = ANY($1::bigint[])",
      [Array.from(ids)],
    );
    const byId = new Map(rows.map((u) => [u.id, u]));
    return ids.map((id) => byId.get(id) ?? null); // preserve order; null for missing
  });
}

// Usage in request scope: await userLoader.load(1); await userLoader.load(2); // batched
```

### Visual
![Request Coalescing & DataLoader Pattern](../assets/visuals/opt-029-request-coalescing-dataloader-pattern.png)

## 30. Response Streaming (Chunked Transfer)

**Part:** Optimization · **Category:** Network, Payload & API Optimization

Streaming large datasets or AI-generated responses piece-by-piece as they are ready rather than buffering the entire payload in memory first.

### Why it matters
Buffering large responses increases memory usage and time-to-first-byte, making systems sluggish and fragile under load. Streaming sends data incrementally, improving perceived latency and allowing clients to start processing earlier. It is essential for large exports, logs, and LLM-style token streams where waiting for full completion is unnecessary.

### How it works
1. **Choose streaming transport:** Use chunked HTTP responses, SSE, or HTTP/2 streams depending on client needs.
2. **Emit chunks incrementally:** Write rows/tokens/events as they are produced.
3. **Flush appropriately:** Avoid buffering in app/proxy layers; set headers like `X-Accel-Buffering: no` where needed.
4. **Handle client disconnects:** Detect cancellations to stop upstream work and free resources.
5. **Signal completion/errors:** Define clear end-of-stream semantics and error framing.

### Trade-offs and pitfalls
- **Error handling mid-stream:** Once bytes are sent, you cannot change HTTP status; use structured error events or trailers where supported.
- **Proxy buffering:** Some proxies buffer by default, negating streaming benefits.
- **Backpressure:** Slow clients can stall producers; apply flow control and timeouts.
- **Operational complexity:** Streaming endpoints are harder to cache, test, and observe than simple request/response.

### Python
```python
import json
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .db import SessionLocal

app = FastAPI()


async def stream_orders(session: AsyncSession) -> AsyncIterator[bytes]:
    result = await session.stream(text("SELECT id, status, total_cents FROM orders ORDER BY id"))
    sent = 0
    async for row in result.mappings():
        yield (json.dumps(dict(row)) + "\n").encode()  # newline-delimited JSON chunk
        sent += 1
    if sent == 0:
        yield b""  # edge-case: empty stream still closes cleanly


@app.get("/orders/stream")
async def orders_stream() -> StreamingResponse:
    session = SessionLocal()
    async def gen() -> AsyncIterator[bytes]:
        try:
            async for chunk in stream_orders(session):
                yield chunk
        finally:
            await session.close()  # release DB connection on completion/cancel

    return StreamingResponse(gen(), media_type="application/x-ndjson")
```

### TypeScript
```typescript
import express, { Request, Response } from "express";
import { Pool } from "pg";

const app = express();
const pool = new Pool({ connectionString: process.env.DATABASE_URL });

app.get("/orders/stream", async (req: Request, res: Response) => {
  res.setHeader("Content-Type", "application/x-ndjson");
  res.setHeader("Transfer-Encoding", "chunked");
  res.setHeader("X-Accel-Buffering", "no"); // hint reverse proxies not to buffer

  const client = await pool.connect();
  try {
    const result = await client.query("SELECT id, status, total_cents FROM orders ORDER BY id");
    if (result.rowCount === 0) {
      res.end(); // edge-case: empty result
      return;
    }
    for (const row of result.rows) {
      if (req.closed) break; // stop work if client disconnects
      res.write(`${JSON.stringify(row)}\n`); // stream chunk immediately
    }
    res.end();
  } catch (err) {
    if (!res.headersSent) res.status(500);
    res.end(JSON.stringify({ error: "stream failed" }));
  } finally {
    client.release(); // always release connection
  }
});
```

### Visual
![Response Streaming (Chunked Transfer)](../assets/visuals/opt-030-response-streaming-chunked-transfer.png)