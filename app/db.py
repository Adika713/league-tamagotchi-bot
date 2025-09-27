# app/db.py
import os
import asyncio
import sour
from typing import Optional, Any, List, Dict
from datetime import datetime

DATABASE_URL = os.getenv("DATABASE_URL")  # e.g. postgres://username:pass@host:5432/dbname

pool: Optional[asyncpg.pool.Pool] = None

async def init_db_pool():
    global pool
    if pool:
        return
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL environment variable is required")
    pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=6)
    await _ensure_schema()

async def _ensure_schema():
    async with pool.acquire() as conn:
        # users, champions, pets, items, challenges
        await conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            discord_id BIGINT UNIQUE NOT NULL,
            coins INTEGER DEFAULT 50
        );
        """)
        await conn.execute("""
        CREATE TABLE IF NOT EXISTS champions (
            key TEXT PRIMARY KEY,
            name TEXT,
            title TEXT,
            blurb TEXT,
            tags TEXT[],
            image_url TEXT
        );
        """)
        await conn.execute("""
        CREATE TABLE IF NOT EXISTS pets (
            id SERIAL PRIMARY KEY,
            owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            champion_key TEXT REFERENCES champions(key),
            hunger INTEGER DEFAULT 100,
            energy INTEGER DEFAULT 100,
            happiness INTEGER DEFAULT 100,
            health INTEGER DEFAULT 100,
            level INTEGER DEFAULT 1,
            xp INTEGER DEFAULT 0,
            last_tick TIMESTAMPTZ DEFAULT now(),
            alive BOOLEAN DEFAULT TRUE
        );
        """)
        await conn.execute("""
        CREATE TABLE IF NOT EXISTS items (
            id SERIAL PRIMARY KEY,
            user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
            item_key TEXT,
            quantity INTEGER DEFAULT 0
        );
        """)
        await conn.execute("""
        CREATE TABLE IF NOT EXISTS challenges (
            id SERIAL PRIMARY KEY,
            challenger_pet INTEGER REFERENCES pets(id),
            target_pet INTEGER REFERENCES pets(id),
            status TEXT,
            created_at TIMESTAMPTZ DEFAULT now()
        );
        """)

# ---------- helper access functions ----------
async def get_or_create_user(discord_id: int) -> Dict[str, Any]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT id, discord_id, coins FROM users WHERE discord_id=$1", discord_id)
        if row:
            return dict(row)
        row = await conn.fetchrow("INSERT INTO users (discord_id, coins) VALUES ($1, $2) RETURNING id, discord_id, coins",
                                  discord_id, 50)
        return dict(row)

async def change_coins_by_user_dbid(user_db_id: int, delta: int):
    async with pool.acquire() as conn:
        await conn.execute("UPDATE users SET coins = coins + $1 WHERE id=$2", delta, user_db_id)

async def add_item(user_db_id: int, item_key: str, qty: int=1):
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT id, quantity FROM items WHERE user_id=$1 AND item_key=$2", user_db_id, item_key)
        if row:
            await conn.execute("UPDATE items SET quantity = $1 WHERE id = $2", row['quantity'] + qty, row['id'])
        else:
            await conn.execute("INSERT INTO items (user_id, item_key, quantity) VALUES ($1, $2, $3)", user_db_id, item_key, qty)

async def consume_item(user_db_id: int, item_key: str, qty: int = 1) -> bool:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT id, quantity FROM items WHERE user_id=$1 AND item_key=$2", user_db_id, item_key)
        if not row:
            return False
        if row['quantity'] < qty:
            return False
        newq = row['quantity'] - qty
        if newq == 0:
            await conn.execute("DELETE FROM items WHERE id=$1", row['id'])
        else:
            await conn.execute("UPDATE items SET quantity=$1 WHERE id=$2", newq, row['id'])
        return True

async def get_items_for_user(user_db_id:int) -> List[Dict[str,Any]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT item_key, quantity FROM items WHERE user_id=$1", user_db_id)
        return [dict(r) for r in rows]

# ---------- champion helpers ----------
async def upsert_champion(key:str, name:str, title:str, blurb:str, tags:List[str], image_url:str):
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO champions (key, name, title, blurb, tags, image_url)
            VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (key) DO UPDATE
            SET name = EXCLUDED.name, title = EXCLUDED.title, blurb = EXCLUDED.blurb, tags = EXCLUDED.tags, image_url = EXCLUDED.image_url
        """, key, name, title, blurb, tags, image_url)

async def get_random_champion_key() -> Optional[str]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT key FROM champions ORDER BY random() LIMIT 1")
        return row['key'] if row else None

async def champion_exists(key:str) -> bool:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT 1 FROM champions WHERE key=$1", key)
        return bool(row)

# ---------- pet helpers ----------
async def create_pet(owner_db_id:int, name:str, champion_key:str) -> Dict[str,Any]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO pets (owner_id, name, champion_key, hunger, energy, happiness, health, level, xp, last_tick, alive)
            VALUES ($1,$2,$3,100,100,100,100,1,0,now(), TRUE)
            RETURNING *
        """, owner_db_id, name, champion_key)
        return dict(row)

async def get_pet_by_owner_discord(discord_id:int) -> Optional[Dict[str,Any]]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT p.* FROM pets p
            JOIN users u ON p.owner_id = u.id
            WHERE u.discord_id=$1
        """, discord_id)
        return dict(row) if row else None

async def get_pet_by_id(pet_id:int) -> Optional[Dict[str,Any]]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM pets WHERE id=$1", pet_id)
        return dict(row) if row else None

async def update_pet(pet:Dict[str,Any]):
    async with pool.acquire() as conn:
        await conn.execute("""
            UPDATE pets SET hunger=$1, energy=$2, happiness=$3, health=$4, level=$5, xp=$6, last_tick=$7, alive=$8 WHERE id=$9
        """, pet['hunger'], pet['energy'], pet['happiness'], pet['health'], pet['level'], pet['xp'], pet['last_tick'], pet['alive'], pet['id'])

async def fetch_all_pets() -> List[Dict[str,Any]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM pets")
        return [dict(r) for r in rows]

# ---------- challenge table helpers (simple) ----------
async def create_challenge(challenger_pet:int, target_pet:int) -> int:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("INSERT INTO challenges (challenger_pet, target_pet, status) VALUES ($1,$2,'pending') RETURNING id", challenger_pet, target_pet)
        return row['id']

async def get_challenge(challenge_id:int) -> Optional[Dict[str,Any]]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM challenges WHERE id=$1", challenge_id)
        return dict(row) if row else None

async def set_challenge_status(challenge_id:int, status:str):
    async with pool.acquire() as conn:
        await conn.execute("UPDATE challenges SET status=$1 WHERE id=$2", status, challenge_id)
