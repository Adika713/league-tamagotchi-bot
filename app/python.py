# bot.py
"""
League Tamagotchi Discord Bot
Author: (generated)
Run: set environment variable DISCORD_TOKEN and run `python bot.py`
Designed to be run as a background worker (e.g., Render).
"""

import os
import asyncio
import sqlite3
import random
import math
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, Tuple, List

import discord
from discord.ext import commands, tasks

# ---------- Configuration (from environment) ----------
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
if not DISCORD_TOKEN:
    raise RuntimeError("Please set DISCORD_TOKEN environment variable.")

DATABASE_PATH = os.getenv("DATABASE_PATH", "tamagotchi.db")
DECAY_INTERVAL_SECONDS = int(os.getenv("DECAY_INTERVAL_SECONDS", "60"))  # background tick
HUNGER_WARNING_THRESHOLD = int(os.getenv("HUNGER_WARNING_THRESHOLD", "30"))
ENERGY_WARNING_THRESHOLD = int(os.getenv("ENERGY_WARNING_THRESHOLD", "20"))
HAPPINESS_WARNING_THRESHOLD = int(os.getenv("HAPPINESS_WARNING_THRESHOLD", "25"))

# ---------- Bot setup ----------
intents = discord.Intents.default()
intents.members = True
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

# ---------- Utility & Database ----------
def conn():
    return sqlite3.connect(DATABASE_PATH, detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES)

def init_db():
    with conn() as c:
        c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            discord_id INTEGER UNIQUE,
            coins INTEGER DEFAULT 0
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS pets (
            id INTEGER PRIMARY KEY,
            owner_id INTEGER,
            name TEXT,
            champion TEXT,
            hunger INTEGER,
            energy INTEGER,
            happiness INTEGER,
            health INTEGER,
            level INTEGER,
            xp INTEGER,
            last_tick TIMESTAMP,
            alive INTEGER DEFAULT 1,
            FOREIGN KEY(owner_id) REFERENCES users(id)
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY,
            user_id INTEGER,
            item_key TEXT,
            quantity INTEGER,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS challenges (
            id INTEGER PRIMARY KEY,
            challenger_pet INTEGER,
            target_pet INTEGER,
            status TEXT,
            created_at TIMESTAMP,
            FOREIGN KEY(challenger_pet) REFERENCES pets(id),
            FOREIGN KEY(target_pet) REFERENCES pets(id)
        )
        """)
    print("Database initialized.")

# ---------- Champion presets ----------
# Small sample of champions with simple stat modifiers and flavor.
CHAMPIONS = {
    "Garen": {"base_hp": 120, "atk": 12, "def": 10, "flavor": "A stoic fighter who stays sturdy."},
    "Ahri": {"base_hp": 90, "atk": 14, "def": 6, "flavor": "Playful magic fox with charm."},
    "Teemo": {"base_hp": 80, "atk": 10, "def": 5, "flavor": "Mischievous yordle that can cause trouble."},
    "Jinx": {"base_hp": 85, "atk": 16, "def": 4, "flavor": "Chaotic sharpshooter who loves explosions."},
    "Yasuo": {"base_hp": 95, "atk": 15, "def": 7, "flavor": "Wind-sword samurai who thrives in duels."},
    "Default": {"base_hp": 100, "atk": 10, "def": 8, "flavor": "A curious summoner's pet."}
}

def champion_stats(champion: str):
    return CHAMPIONS.get(champion, CHAMPIONS["Default"])

# ---------- Dataclasses ----------
@dataclass
class UserData:
    id: Optional[int]
    discord_id: int
    coins: int

@dataclass
class Pet:
    id: Optional[int]
    owner_id: int
    name: str
    champion: str
    hunger: int
    energy: int
    happiness: int
    health: int
    level: int
    xp: int
    last_tick: datetime
    alive: bool

# ---------- Database helpers ----------
def get_or_create_user(discord_id: int) -> UserData:
    with conn() as c:
        cur = c.cursor()
        cur.execute("SELECT id, discord_id, coins FROM users WHERE discord_id = ?", (discord_id,))
        row = cur.fetchone()
        if row:
            return UserData(*row)
        cur.execute("INSERT INTO users (discord_id, coins) VALUES (?, ?)", (discord_id, 50))
        uid = cur.lastrowid
        return UserData(uid, discord_id, 50)

def save_user(user: UserData):
    with conn() as c:
        c.execute("UPDATE users SET coins=? WHERE id=?", (user.coins, user.id))

def create_pet(owner_id: int, name: str, champion: str) -> Pet:
    now = datetime.utcnow()
    base_hp = champion_stats(champion)["base_hp"]
    with conn() as c:
        c.execute("""
            INSERT INTO pets (owner_id, name, champion, hunger, energy, happiness, health, level, xp, last_tick, alive)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (owner_id, name, champion, 100, 100, 100, base_hp, 1, 0, now, 1))
        pid = c.lastrowid
    return get_pet_by_id(pid)

def get_pet_by_owner(discord_id: int) -> Optional[Pet]:
    user = get_or_create_user(discord_id)
    with conn() as c:
        c.execute("SELECT * FROM pets WHERE owner_id = ?", (user.id,))
        row = c.fetchone()
    if not row:
        return None
    return _row_to_pet(row)

def get_pet_by_id(pet_id: int) -> Optional[Pet]:
    with conn() as c:
        c.execute("SELECT * FROM pets WHERE id = ?", (pet_id,))
        row = c.fetchone()
    return _row_to_pet(row) if row else None

def _row_to_pet(row: Tuple) -> Pet:
    (id_, owner_id, name, champion, hunger, energy, happiness, health, level, xp, last_tick, alive) = row
    if isinstance(last_tick, str):
        try:
            last_tick_dt = datetime.fromisoformat(last_tick)
        except Exception:
            last_tick_dt = datetime.utcnow()
    else:
        last_tick_dt = last_tick or datetime.utcnow()
    return Pet(id_, owner_id, name, champion, hunger, energy, happiness, health, level, xp, last_tick_dt, bool(alive))

def update_pet(p: Pet):
    with conn() as c:
        c.execute("""
            UPDATE pets SET hunger=?, energy=?, happiness=?, health=?, level=?, xp=?, last_tick=?, alive=?
            WHERE id=?
        """, (p.hunger, p.energy, p.happiness, p.health, p.level, p.xp, p.last_tick, int(p.alive), p.id))

def add_item_to_user(user_db_id: int, item_key: str, qty: int = 1):
    with conn() as c:
        c.execute("SELECT id, quantity FROM items WHERE user_id=? AND item_key=?", (user_db_id, item_key))
        row = c.fetchone()
        if row:
            cid, quantity = row
            c.execute("UPDATE items SET quantity=? WHERE id=?", (quantity + qty, cid))
        else:
            c.execute("INSERT INTO items (user_id, item_key, quantity) VALUES (?, ?, ?)", (user_db_id, item_key, qty))

def get_items_for_user(user_db_id: int) -> List[Tuple[str, int]]:
    with conn() as c:
        c.execute("SELECT item_key, quantity FROM items WHERE user_id=?", (user_db_id,))
        return c.fetchall()

def consume_item(user_db_id: int, item_key: str, qty: int = 1) -> bool:
    with conn() as c:
        c.execute("SELECT id, quantity FROM items WHERE user_id=? AND item_key=?", (user_db_id, item_key))
        row = c.fetchone()
        if not row:
            return False
        cid, quantity = row
        if quantity < qty:
            return False
        newq = quantity - qty
        if newq == 0:
            c.execute("DELETE FROM items WHERE id=?", (cid,))
        else:
            c.execute("UPDATE items SET quantity=? WHERE id=?", (newq, cid))
        return True

def change_coins(user_db_id: int, delta: int):
    with conn() as c:
        c.execute("UPDATE users SET coins = coins + ? WHERE id=?", (delta, user_db_id))

def get_user_by_db_id(user_db_id: int) -> UserData:
    with conn() as c:
        c.execute("SELECT id, discord_id, coins FROM users WHERE id=?", (user_db_id,))
        row = c.fetchone()
    return UserData(*row)

# ---------- Game logic ----------
def clamp(val, a=0, b=100):
    return max(a, min(b, val))

def tick_pet(pet: Pet, seconds: int) -> Pet:
    """Apply decay over given seconds to a pet and return updated instance (in-memory)."""
    # per-second decay rates (tweakable)
    hunger_decay_per_min = 1.0  # per minute
    energy_decay_per_min = 0.8
    happiness_decay_per_min = 0.5

    minutes = seconds / 60.0
    pet.hunger = clamp(int(pet.hunger - hunger_decay_per_min * minutes))
    pet.energy = clamp(int(pet.energy - energy_decay_per_min * minutes))
    pet.happiness = clamp(int(pet.happiness - happiness_decay_per_min * minutes))

    # hunger or energy too low -> health loss
    if pet.hunger <= 0:
        pet.health = clamp(int(pet.health - 2 * minutes), 0, 9999)
    if pet.energy <= 0:
        pet.health = clamp(int(pet.health - 1.5 * minutes), 0, 9999)

    # dead if health reaches 0
    if pet.health <= 0:
        pet.alive = False

    pet.last_tick = datetime.utcnow()
    return pet

def xp_for_level(level:int) -> int:
    return 50 + (level-1) * 30

def maybe_level_up(pet: Pet) -> Tuple[Pet, bool]:
    leveled = False
    while pet.xp >= xp_for_level(pet.level):
        pet.xp -= xp_for_level(pet.level)
        pet.level += 1
        pet.health += 10  # increase base health on level
        pet.hunger = clamp(pet.hunger + 10)
        pet.happiness = clamp(pet.happiness + 10)
        leveled = True
    return pet, leveled

# ---------- Activities ----------
FEED_ITEMS = {
    "poro_snack": {"label": "Poro Snack", "desc": "Restores hunger and happiness.", "hunger": 30, "happiness": 10, "cost": 8},
    "health_potion": {"label": "Health Potion", "desc": "Heals your pet.", "health": 30, "cost": 12},
    "mana_biscuit": {"label": "Mana Biscuit", "desc": "Restores energy.", "energy": 40, "cost": 10},
}

SHOP = {
    "poro_snack": FEED_ITEMS["poro_snack"],
    "health_potion": FEED_ITEMS["health_potion"],
    "mana_biscuit": FEED_ITEMS["mana_biscuit"],
    "mystery_box": {"label": "Mystery Box", "desc": "Chance for good or strange effects.", "cost": 20}
}

async def feed_pet_cmd(owner: discord.User, pet: Pet, item_key: str) -> str:
    user_db = get_or_create_user(owner.id)
    if not consume_item(user_db.id, item_key):
        return f"You don't have any `{item_key}` to feed. Buy some in the shop (`!shop`)."
    effects = SHOP.get(item_key, {})
    message = []
    if "hunger" in effects:
        pet.hunger = clamp(pet.hunger + effects["hunger"])
        message.append(f"Hunger +{effects['hunger']}")
    if "happiness" in effects:
        pet.happiness = clamp(pet.happiness + effects["happiness"])
        message.append(f"Happiness +{effects['happiness']}")
    if "health" in effects:
        pet.health = clamp(pet.health + effects["health"], 0, 9999)
        message.append(f"Health +{effects['health']}")
    if "energy" in effects:
        pet.energy = clamp(pet.energy + effects["energy"])
        message.append(f"Energy +{effects['energy']}")
    pet.last_tick = datetime.utcnow()
    update_pet(pet)
    return f"You fed **{pet.name} ({pet.champion})**: " + ", ".join(message)

async def play_with_pet(owner: discord.User, pet: Pet) -> Tuple[str,int]:
    """Simple minigame: react to a quick math or RNG challenge for higher happiness and possible coins."""
    # mini game: guess a number 1-5 in 2 attempts (simulated here, to keep it in-chat synchronous)
    # Since we can't ask interactive follow-ups in all environments reliably, we simulate a quick RNG "minigame".
    outcome = random.random()
    if outcome < 0.6:
        gain = random.randint(5, 12)
        pet.happiness = clamp(pet.happiness + random.randint(8, 18))
        pet.energy = clamp(pet.energy - random.randint(5, 10))
        change_coins(get_or_create_user(owner.id).id, gain)
        pet.xp += 10
        update_pet(pet)
        return (f"You played with **{pet.name}** — good fun! Happiness up. You earned {gain} coins.", gain)
    else:
        pet.happiness = clamp(pet.happiness + random.randint(3, 8))
        pet.energy = clamp(pet.energy - random.randint(7, 12))
        pet.xp += 4
        update_pet(pet)
        return (f"You played with **{pet.name}** — it was okay. A little happiness gained.", 0)

async def train_pet(owner: discord.User, pet: Pet) -> str:
    """Training consumes energy for XP and some coin reward chance."""
    if pet.energy < 15:
        return "Your pet is too tired to train. Let it rest or give an energy item."
    pet.energy = clamp(pet.energy - 15)
    xp_gain = random.randint(12, 25)
    pet.xp += xp_gain
    # coin reward
    if random.random() < 0.5:
        coins = random.randint(3, 12)
        change_coins(get_or_create_user(owner.id).id, coins)
        msg = f"Training successful: +{xp_gain} XP and +{coins} coins."
    else:
        msg = f"Training successful: +{xp_gain} XP."
    pet, leveled = maybe_level_up(pet)
    update_pet(pet)
    if leveled:
        msg += f" **{pet.name} leveled up to {pet.level}!**"
    return msg

async def sleep_pet(owner: discord.User, pet: Pet, minutes: int = 30) -> str:
    """Sleep to recover energy over a period immediately simulated."""
    # Simulate sleep instantly: recover energy and happiness
    energy_gain = min(100 - pet.energy, int(minutes * 1.5))
    pet.energy = clamp(pet.energy + energy_gain)
    pet.hunger = clamp(pet.hunger - int(minutes * 0.2))  # sleeping makes you slightly hungrier
    pet.happiness = clamp(pet.happiness + int(minutes * 0.5))
    pet.last_tick = datetime.utcnow()
    update_pet(pet)
    return f"{pet.name} slept for {minutes} minutes: Energy +{energy_gain}, Hunger -{int(minutes*0.2)}."

# ---------- Fight System ----------
def compute_battle_stats(pet: Pet) -> Dict[str, Any]:
    base = champion_stats(pet.champion)
    atk = base["atk"] + int(pet.level * 1.2) + (pet.happiness // 20)
    defense = base["def"] + int(pet.level * 0.9) + (pet.hunger // 30)
    hp = base["base_hp"] + int(pet.level * 5) + (pet.health // 5)
    return {"atk": atk, "def": defense, "hp": hp}

async def simulate_duel(p1: Pet, p2: Pet) -> Tuple[Pet, Pet, str]:
    s1 = compute_battle_stats(p1)
    s2 = compute_battle_stats(p2)

    log = []
    # Simple turn-based simulation with randomness
    attacker, defender = (p1, p2) if random.random() < 0.5 else (p2, p1)
    s_att = compute_battle_stats(attacker)
    s_def = compute_battle_stats(defender)
    hp_att = s_att["hp"]
    hp_def = s_def["hp"]
    rounds = 0
    while hp_att > 0 and hp_def > 0 and rounds < 20:
        rounds += 1
        # attacker's damage = atk - def*0.5 plus some variance
        dmg = max(1, int(s_att["atk"] - s_def["def"] * 0.5 + random.randint(-3, 6)))
        hp_def -= dmg
        log.append(f"{attacker.name} hits {defender.name} for {dmg} dmg (hp left: {max(0, hp_def)})")
        if hp_def <= 0:
            winner = attacker
            loser = defender
            break
        # swap roles
        attacker, defender = defender, attacker
        s_att, s_def = s_def, s_att
        hp_att, hp_def = hp_def, hp_att
    else:
        # tie-breaker by remaining hp
        if hp_att >= hp_def:
            winner = p1 if attacker == p1 else p2
            loser = p2 if winner == p1 else p1
        else:
            winner = p2 if attacker == p2 else p1
            loser = p1 if winner == p2 else p2

    # Apply consequences: Winner gets XP, loser loses some happiness/health
    winner_db = get_pet_by_id(winner.id)
    loser_db = get_pet_by_id(loser.id)
    winner_db.xp += 30 + random.randint(0, 20)
    change_coins(get_user_by_db_id(winner_db.owner_id).id, 10)
    loser_db.happiness = clamp(loser_db.happiness - random.randint(8, 18))
    loser_db.health = clamp(loser_db.health - random.randint(5, 20))
    loser_db.energy = clamp(loser_db.energy - random.randint(5, 20))
    winner_db, _ = maybe_level_up(winner_db)
    update_pet(winner_db)
    update_pet(loser_db)
    summary = f"**{winner_db.name}** (owner <@{get_user_by_db_id(winner_db.owner_id).discord_id}>) defeated **{loser_db.name}**!"
    return winner_db, loser_db, summary

# ---------- Background tasks ----------
@tasks.loop(seconds=DECAY_INTERVAL_SECONDS)
async def decay_loop():
    try:
        now = datetime.utcnow()
        with conn() as c:
            c.execute("SELECT * FROM pets")
            rows = c.fetchall()
        for row in rows:
            pet = _row_to_pet(row)
            # compute seconds since last tick
            delta = now - (pet.last_tick or now)
            seconds = int(delta.total_seconds())
            if seconds <= 0:
                continue
            pet = tick_pet(pet, seconds)
            update_pet(pet)
            # Send DM warnings
            owner_row = get_user_by_db_id(pet.owner_id)
            discord_id = owner_row.discord_id
            try:
                user = await bot.fetch_user(discord_id)
            except Exception:
                user = None
            if user:
                if pet.alive is False:
                    try:
                        await user.send(f"💀 **{pet.name} ({pet.champion})** has passed away... Take care of your pets.")
                    except Exception:
                        pass
                    continue
                # hunger warnings
                if pet.hunger <= HUNGER_WARNING_THRESHOLD:
                    try:
                        await user.send(f"🍖 **{pet.name}** is hungry (hunger {pet.hunger}). Use `!feed` or buy snacks in `!shop`.")
                    except Exception:
                        pass
                if pet.energy <= ENERGY_WARNING_THRESHOLD:
                    try:
                        await user.send(f"💤 **{pet.name}** is low on energy (energy {pet.energy}). Consider `!sleep` or a `mana_biscuit`.")
                    except Exception:
                        pass
                if pet.happiness <= HAPPINESS_WARNING_THRESHOLD:
                    try:
                        await user.send(f"😕 **{pet.name}** seems sad (happiness {pet.happiness}). Play (`!play`) or give snacks.")
                    except Exception:
                        pass
    except Exception as e:
        print("Error in decay_loop:", e)

# ---------- Bot Events ----------
@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    print("------")
    init_db()
    if not decay_loop.is_running():
        decay_loop.start()

# ---------- Commands ----------
@bot.command(name="help")
async def help_cmd(ctx):
    embed = discord.Embed(title="League Tamagotchi Help", color=discord.Color.blue())
    embed.add_field(name="!adopt <champion> <name>", value="Adopt a new pet with a LoL champion theme.", inline=False)
    embed.add_field(name="!status", value="Show your pet's current status.", inline=False)
    embed.add_field(name="!feed <item_key>", value="Feed your pet using an item from your inventory.", inline=False)
    embed.add_field(name="!shop", value="View shop items. Use `!buy <item_key>` to purchase.", inline=False)
    embed.add_field(name="!inventory", value="Check your items.", inline=False)
    embed.add_field(name="!play", value="Play with your pet (minigame).", inline=False)
    embed.add_field(name="!train", value="Train your pet to gain XP.", inline=False)
    embed.add_field(name="!sleep [minutes]", value="Put your pet to sleep to recover energy.", inline=False)
    embed.add_field(name="!challenge @user", value="Challenge another player's pet to a duel.", inline=False)
    embed.set_footer(text="Tip: Keep hunger/energy/happiness above 30 to stay safe.")
    await ctx.send(embed=embed)

@bot.command(name="adopt")
async def adopt_cmd(ctx, champion: str, *, name: str):
    champion = champion.title()
    if champion not in CHAMPIONS:
        await ctx.send(f"Champion `{champion}` unknown. Available: {', '.join(CHAMPIONS.keys())}")
        return
    user_db = get_or_create_user(ctx.author.id)
    existing = get_pet_by_owner(ctx.author.id)
    if existing:
        await ctx.send("You already own a pet. You can't adopt another yet. Release it with `!release` first.")
        return
    pet = create_pet(user_db.id, name, champion)
    await ctx.author.send(f"🎉 You adopted **{pet.name} ({pet.champion})**! It has {pet.health} HP and is ready to adventure.")
    await ctx.send(f"{ctx.author.mention} adopted **{pet.name}** as a {pet.champion}. Check your DMs!")

@bot.command(name="status")
async def status_cmd(ctx):
    pet = get_pet_by_owner(ctx.author.id)
    if not pet:
        await ctx.send("You have no pet yet. Adopt one with `!adopt <champion> <name>`.")
        return
    embed = discord.Embed(title=f"{pet.name} ({pet.champion}) — Level {pet.level}", color=discord.Color.purple())
    embed.add_field(name="Health", value=str(pet.health), inline=True)
    embed.add_field(name="Hunger", value=str(pet.hunger), inline=True)
    embed.add_field(name="Energy", value=str(pet.energy), inline=True)
    embed.add_field(name="Happiness", value=str(pet.happiness), inline=True)
    embed.add_field(name="XP", value=f"{pet.xp}/{xp_for_level(pet.level)}", inline=True)
    embed.add_field(name="Alive", value=str(pet.alive), inline=True)
    embed.set_footer(text=f"Champion flavor: {champion_stats(pet.champion)['flavor']}")
    await ctx.send(embed=embed)

@bot.command(name="shop")
async def shop_cmd(ctx):
    embed = discord.Embed(title="Tamago Shop", color=discord.Color.gold())
    for key, info in SHOP.items():
        embed.add_field(name=f"{key} — {info['label']}", value=f"{info['desc']} Cost: {info['cost']} coins", inline=False)
    await ctx.send(embed=embed)

@bot.command(name="buy")
async def buy_cmd(ctx, item_key: str, quantity: int = 1):
    item_key = item_key.lower()
    if item_key not in SHOP:
        await ctx.send("That item doesn't exist in the shop.")
        return
    user_db = get_or_create_user(ctx.author.id)
    total_cost = SHOP[item_key]["cost"] * quantity
    if user_db.coins < total_cost:
        await ctx.send(f"You need {total_cost} coins but have {user_db.coins}.")
        return
    change_coins(user_db.id, -total_cost)
    add_item_to_user(user_db.id, item_key, quantity)
    await ctx.send(f"Purchased {quantity}x {SHOP[item_key]['label']} for {total_cost} coins.")

@bot.command(name="inventory")
async def inventory_cmd(ctx):
    user_db = get_or_create_user(ctx.author.id)
    items = get_items_for_user(user_db.id)
    if not items:
        await ctx.send("Your inventory is empty.")
        return
    lines = [f"{label}: {qty}" for (label, qty) in items]
    await ctx.send("Your inventory:\n" + "\n".join(lines))

@bot.command(name="feed")
async def feed_cmd(ctx, item_key: str):
    pet = get_pet_by_owner(ctx.author.id)
    if not pet:
        await ctx.send("You don't have a pet to feed.")
        return
    res = await feed_pet_cmd(ctx.author, pet, item_key.lower())
    await ctx.send(res)

@bot.command(name="play")
async def play_cmd(ctx):
    pet = get_pet_by_owner(ctx.author.id)
    if not pet:
        await ctx.send("You don't have a pet to play with.")
        return
    msg, coins = await play_with_pet(ctx.author, pet)
    await ctx.send(msg)

@bot.command(name="train")
async def train_cmd(ctx):
    pet = get_pet_by_owner(ctx.author.id)
    if not pet:
        await ctx.send("Get a pet first (`!adopt`).")
        return
    msg = await train_pet(ctx.author, pet)
    await ctx.send(msg)

@bot.command(name="sleep")
async def sleep_cmd(ctx, minutes: int = 30):
    pet = get_pet_by_owner(ctx.author.id)
    if not pet:
        await ctx.send("You have no pet to sleep.")
        return
    msg = await sleep_pet(ctx.author, pet, minutes)
    await ctx.send(msg)

@bot.command(name="release")
async def release_cmd(ctx, confirm: Optional[str] = None):
    pet = get_pet_by_owner(ctx.author.id)
    if not pet:
        await ctx.send("You have no pet.")
        return
    if confirm != "confirm":
        await ctx.send(f"Are you sure? Releasing your pet is permanent. If yes, run `!release confirm`.")
        return
    with conn() as c:
        c.execute("DELETE FROM pets WHERE id=?", (pet.id,))
        c.execute("DELETE FROM items WHERE user_id=?", (pet.owner_id,))
    await ctx.send(f"You released **{pet.name}**. Farewell.")

# Challenge and duel
@bot.command(name="challenge")
async def challenge_cmd(ctx, target: discord.Member):
    challenger_pet = get_pet_by_owner(ctx.author.id)
    target_pet = get_pet_by_owner(target.id)
    if not challenger_pet or not target_pet:
        await ctx.send("Both players must have pets to duel.")
        return
    if challenger_pet.id == target_pet.id:
        await ctx.send("You can't challenge your own pet.")
        return
    # Create a challenge entry and DM the target
    now = datetime.utcnow()
    with conn() as c:
        c.execute("INSERT INTO challenges (challenger_pet, target_pet, status, created_at) VALUES (?, ?, ?, ?)",
                  (challenger_pet.id, target_pet.id, "pending", now))
        cid = c.lastrowid
    try:
        await target.send(f"You have been challenged to a duel by {ctx.author.display_name}! Accept with `!accept {cid}` or decline with `!decline {cid}` (in server or DM).")
    except Exception:
        await ctx.send("Couldn't DM the target, but the challenge was created. They must accept in server by `!accept` or `!decline`.")
    await ctx.send(f"Challenge #{cid} sent to {target.mention}. Waiting for acceptance...")

@bot.command(name="accept")
async def accept_cmd(ctx, challenge_id: int):
    with conn() as c:
        c.execute("SELECT challenger_pet, target_pet, status FROM challenges WHERE id=?", (challenge_id,))
        row = c.fetchone()
        if not row:
            await ctx.send("No such challenge.")
            return
        challenger_pet_id, target_pet_id, status = row
        if status != "pending":
            await ctx.send("This challenge is not pending.")
            return
        # confirm ctx.author is target
        target_pet = get_pet_by_owner(ctx.author.id)
        if not target_pet or target_pet.id != target_pet_id:
            await ctx.send("You are not the target of this challenge.")
            return
        c.execute("UPDATE challenges SET status='accepted' WHERE id=?", (challenge_id,))
    # Simulate duel
    cp = get_pet_by_id(challenger_pet_id)
    tp = get_pet_by_id(target_pet_id)
    await ctx.send("Duel starting... simulating now.")
    winner, loser, summary = await simulate_duel(cp, tp)
    await ctx.send(summary)

@bot.command(name="decline")
async def decline_cmd(ctx, challenge_id: int):
    with conn() as c:
        c.execute("SELECT challenger_pet, target_pet, status FROM challenges WHERE id=?", (challenge_id,))
        row = c.fetchone()
        if not row:
            await ctx.send("No such challenge.")
            return
        challenger_pet_id, target_pet_id, status = row
        target_pet = get_pet_by_owner(ctx.author.id)
        if not target_pet or target_pet.id != target_pet_id:
            await ctx.send("You are not the target of this challenge.")
            return
        c.execute("UPDATE challenges SET status='declined' WHERE id=?", (challenge_id,))
    await ctx.send("You declined the challenge.")

# ---------- Admin / utility ----------
@bot.command(name="debug_pets")
@commands.is_owner()
async def debug_pets(ctx):
    with conn() as c:
        c.execute("SELECT id, owner_id, name, champion, hunger, energy, happiness, health, level, xp, alive FROM pets")
        rows = c.fetchall()
    lines = []
    for r in rows:
        lines.append(str(r))
    await ctx.send("Pets:```\n" + "\n".join(lines) + "\n```")

# ---------- Run ----------
if __name__ == "__main__":
    init_db()
    bot.run(DISCORD_TOKEN)
