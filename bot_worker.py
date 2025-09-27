# bot_worker.py
import os
import asyncio
import random
from datetime import datetime, timezone, timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks

from app import db
from app.champions import fetch_and_store_champions

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
if not DISCORD_TOKEN:
    raise RuntimeError("Set DISCORD_TOKEN env var")

DECAY_INTERVAL_SECONDS = int(os.getenv("DECAY_INTERVAL_SECONDS", "60"))
HUNGER_WARNING = int(os.getenv("HUNGER_WARNING_THRESHOLD", "30"))
ENERGY_WARNING = int(os.getenv("ENERGY_WARNING_THRESHOLD", "20"))
HAPPINESS_WARNING = int(os.getenv("HAPPINESS_WARNING_THRESHOLD", "25"))

intents = discord.Intents.default()
intents.members = True  # required if you plan to access member lists (enable in dev portal if >100 guilds)

bot = commands.Bot(command_prefix="!", intents=intents, application_id=None)

# ---------- utility ----------
def clamp(v, a=0, b=100):
    return max(a, min(b, v))

# ---------- game configs ----------
SHOP = {
    "poro_snack": {"label":"Poro Snack","desc":"Restores hunger & happiness","hunger":30,"happiness":10,"cost":8},
    "health_potion": {"label":"Health Potion","desc":"Heals your pet","health":30,"cost":12},
    "mana_biscuit": {"label":"Mana Biscuit","desc":"Restores energy","energy":40,"cost":10},
    "mystery_box": {"label":"Mystery Box","desc":"Chance of weird effects","cost":20}
}

def xp_for_level(level:int)->int:
    return 50 + (level-1)*30

def tick_pet_logic(pet, seconds:int):
    minutes = seconds/60.0
    hunger_decay = 1.0 * minutes
    energy_decay = 0.8 * minutes
    happiness_decay = 0.5 * minutes
    pet['hunger'] = clamp(int(pet['hunger'] - hunger_decay))
    pet['energy'] = clamp(int(pet['energy'] - energy_decay))
    pet['happiness'] = clamp(int(pet['happiness'] - happiness_decay))
    if pet['hunger'] <= 0:
        pet['health'] = clamp(int(pet['health'] - 2 * minutes), 0, 9999)
    if pet['energy'] <= 0:
        pet['health'] = clamp(int(pet['health'] - 1.5 * minutes), 0, 9999)
    if pet['health'] <= 0:
        pet['alive'] = False
    pet['last_tick'] = datetime.now(timezone.utc)
    return pet

async def maybe_level_up(pet):
    leveled = False
    while pet['xp'] >= xp_for_level(pet['level']):
        pet['xp'] -= xp_for_level(pet['level'])
        pet['level'] += 1
        pet['health'] += 10
        pet['hunger'] = clamp(pet['hunger'] + 10)
        pet['happiness'] = clamp(pet['happiness'] + 10)
        leveled = True
    return pet, leveled

# ---------- bot lifecycle ----------
@bot.event
async def on_ready():
    print("Bot ready:", bot.user)
    await db.init_db_pool()
    # fetch champions into DB (if not present or to update)
    try:
        await fetch_and_store_champions()
        print("Champion roster refreshed from Data Dragon.")
    except Exception as e:
        print("Champion fetch failed:", e)
    if not decay_loop.is_running():
        decay_loop.start()
    # Register slash commands globally (or to a TEST_GUILD if you prefer faster dev)
    try:
        await bot.tree.sync()
        print("Slash commands synced.")
    except Exception as e:
        print("Slash sync error:", e)

# ---------- background decay ----------
@tasks.loop(seconds=DECAY_INTERVAL_SECONDS)
async def decay_loop():
    try:
        pets = await db.fetch_all_pets()
        now = datetime.now(timezone.utc)
        for p in pets:
            last_tick = p['last_tick'] or now
            if isinstance(last_tick, str):
                last_tick = datetime.fromisoformat(last_tick)
            delta = now - last_tick
            seconds = int(delta.total_seconds())
            if seconds <= 0:
                continue
            p = tick_pet_logic(p, seconds)
            await db.update_pet(p)
            # send DM warnings
            owner_row = await db.get_or_create_user_by_dbid(p['owner_id']) if hasattr(db, 'get_or_create_user_by_dbid') else None
            # fallback: we can find discord_id via join query
            async with db.pool.acquire() as conn:
                row = await conn.fetchrow("SELECT discord_id FROM users WHERE id=$1", p['owner_id'])
                discord_id = row['discord_id'] if row else None
            if not discord_id:
                continue
            try:
                user = await bot.fetch_user(discord_id)
            except:
                user = None
            if not user:
                continue
            if not p['alive']:
                try:
                    await user.send(f"💀 **{p['name']} ({p['champion_key']})** has passed away. You can adopt a new pet with `/adopt`.")
                except:
                    pass
                continue
            if p['hunger'] <= HUNGER_WARNING:
                try:
                    await user.send(f"🍖 **{p['name']}** is hungry (hunger {p['hunger']}). Use `/feed` or buy snacks in `/shop`.")
                except:
                    pass
            if p['energy'] <= ENERGY_WARNING:
                try:
                    await user.send(f"💤 **{p['name']}** is low on energy (energy {p['energy']}). Consider `/sleep` or a `mana_biscuit`.")
                except:
                    pass
            if p['happiness'] <= HAPPINESS_WARNING:
                try:
                    await user.send(f"😕 **{p['name']}** seems sad (happiness {p['happiness']}). Play (`/play`) or give snacks.")
                except:
                    pass
    except Exception as e:
        print("Decay loop error:", e)

# ---------- small DB helper for the loop (add if missing) ----------
# we add a convenience function in db module if not present.
async def ensure_db_helpers_present():
    # some helper functions are implemented above in app/db.py. If not, we add shim functions.
    if not hasattr(db, "get_or_create_user_by_dbid"):
        async def get_or_create_user_by_dbid(user_db_id:int):
            async with db.pool.acquire() as conn:
                return await conn.fetchrow("SELECT id, discord_id, coins FROM users WHERE id=$1", user_db_id)
        db.get_or_create_user_by_dbid = get_or_create_user_by_dbid

# ---------- slash commands ----------
@bot.tree.command(name="help")
async def slash_help(interaction: discord.Interaction):
    embed = discord.Embed(title="League Tamagotchi — Help")
    embed.add_field(name="/adopt <champion> <name>", value="Adopt a champion-themed pet", inline=False)
    embed.add_field(name="/status", value="Show pet status", inline=False)
    embed.add_field(name="/feed <item_key>", value="Feed pet with an item", inline=False)
    embed.add_field(name="/shop", value="View shop", inline=False)
    embed.add_field(name="/buy <item_key> <qty>", value="Buy from shop", inline=False)
    embed.add_field(name="/inventory", value="Check your inventory", inline=False)
    embed.add_field(name="/play", value="Play with your pet (minigame)", inline=False)
    embed.add_field(name="/train", value="Train to gain XP", inline=False)
    embed.add_field(name="/sleep <minutes>", value="Put pet to sleep", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="adopt")
@app_commands.describe(champion="Champion key (e.g. Garen) or 'random'", name="Pet name")
async def adopt(interaction: discord.Interaction, champion: str, name: str):
    await interaction.response.defer(thinking=True, ephemeral=False)
    await db.init_db_pool()
    user = await db.get_or_create_user(interaction.user.id)
    existing = await db.get_pet_by_owner_discord(interaction.user.id)
    if existing:
        await interaction.followup.send("You already own a pet. Release it first with `/release`.")
        return
    champion_key = champion
    if champion.lower() == "random":
        champion_key = await db.get_random_champion_key()
    else:
        # normalize champion string to keys stored in DB (Data Dragon uses specific keys; attempt uppercase first letter)
        champion_key = champion.title()
    # ensure champion exists
    if not await db.champion_exists(champion_key):
        await interaction.followup.send("Champion not found. Try `/adopt random` or give a valid champion key.")
        return
    pet = await db.create_pet(user['id'], name, champion_key)
    try:
        await interaction.user.send(f"🎉 You adopted **{pet['name']} ({pet['champion_key']})**!")
    except:
        pass
    await interaction.followup.send(f"{interaction.user.mention} adopted **{pet['name']}** ({pet['champion_key']}). Check your DMs.")

@bot.tree.command(name="status")
async def status(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=False)
    await db.init_db_pool()
    pet = await db.get_pet_by_owner_discord(interaction.user.id)
    if not pet:
        await interaction.followup.send("You have no pet. Adopt one with `/adopt`.")
        return
    # retrieve champion flavor from champions table
    async with db.pool.acquire() as conn:
        champ = await conn.fetchrow("SELECT name, title, blurb, image_url, tags FROM champions WHERE key=$1", pet['champion_key'])
    embed = discord.Embed(title=f"{pet['name']} — {champ['name'] if champ else pet['champion_key']}")
    embed.add_field(name="Champion", value=str(pet['champion_key']), inline=True)
    embed.add_field(name="Level", value=str(pet['level']), inline=True)
    embed.add_field(name="Health", value=str(pet['health']), inline=True)
    embed.add_field(name="Hunger", value=str(pet['hunger']), inline=True)
    embed.add_field(name="Energy", value=str(pet['energy']), inline=True)
    embed.add_field(name="Happiness", value=str(pet['happiness']), inline=True)
    embed.set_footer(text=(champ['blurb'] if champ else ""))
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="shop")
async def shop_cmd(interaction: discord.Interaction):
    embed = discord.Embed(title="Shop")
    for key, info in SHOP.items():
        embed.add_field(name=f"{key} — {info['label']}", value=f"{info['desc']} Cost: {info['cost']} coins", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="buy")
@app_commands.describe(item_key="shop key", quantity="how many")
async def buy(interaction: discord.Interaction, item_key: str, quantity: int = 1):
    await interaction.response.defer(ephemeral=True)
    await db.init_db_pool()
    item_key = item_key.lower()
    if item_key not in SHOP:
        await interaction.followup.send("Item not found.")
        return
    user = await db.get_or_create_user(interaction.user.id)
    total = SHOP[item_key]['cost'] * quantity
    if user['coins'] < total:
        await interaction.followup.send(f"You need {total} coins but have {user['coins']}.")
        return
    await db.change_coins_by_user_dbid(user['id'], -total)
    await db.add_item(user['id'], item_key, quantity)
    await interaction.followup.send(f"Purchased {quantity}x {SHOP[item_key]['label']} for {total} coins.", ephemeral=True)

@bot.tree.command(name="inventory")
async def inventory(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    await db.init_db_pool()
    user = await db.get_or_create_user(interaction.user.id)
    items = await db.get_items_for_user(user['id'])
    if not items:
        await interaction.followup.send("Inventory empty.", ephemeral=True)
        return
    lines = [f"{it['item_key']}: {it['quantity']}" for it in items]
    await interaction.followup.send("Your inventory:\n" + "\n".join(lines), ephemeral=True)

@bot.tree.command(name="feed")
@app_commands.describe(item_key="item key from inventory")
async def feed(interaction: discord.Interaction, item_key: str):
    await interaction.response.defer()
    await db.init_db_pool()
    pet = await db.get_pet_by_owner_discord(interaction.user.id)
    if not pet:
        await interaction.followup.send("No pet to feed.")
        return
    user = await db.get_or_create_user(interaction.user.id)
    ok = await db.consume_item(user['id'], item_key)
    if not ok:
        await interaction.followup.send("You don't own that item.")
        return
    effects = SHOP.get(item_key, {})
    msgs = []
    if "hunger" in effects:
        pet['hunger'] = clamp(pet['hunger'] + effects['hunger'])
        msgs.append(f"Hunger +{effects['hunger']}")
    if "health" in effects:
        pet['health'] = clamp(pet['health'] + effects['health'])
        msgs.append(f"Health +{effects['health']}")
    if "energy" in effects:
        pet['energy'] = clamp(pet['energy'] + effects['energy'])
        msgs.append(f"Energy +{effects['energy']}")
    if "happiness" in effects:
        pet['happiness'] = clamp(pet['happiness'] + effects['happiness'])
        msgs.append(f"Happiness +{effects['happiness']}")
    pet['last_tick'] = datetime.now(timezone.utc)
    await db.update_pet(pet)
    await interaction.followup.send("Fed your pet: " + ", ".join(msgs))

@bot.tree.command(name="play")
async def play(interaction: discord.Interaction):
    await interaction.response.defer()
    await db.init_db_pool()
    pet = await db.get_pet_by_owner_discord(interaction.user.id)
    if not pet:
        await interaction.followup.send("No pet to play with.")
        return
    # simple RNG mini-outcome
    if random.random() < 0.6:
        gain = random.randint(5, 12)
        pet['happiness'] = clamp(pet['happiness'] + random.randint(8, 18))
        pet['energy'] = clamp(pet['energy'] - random.randint(5, 10))
        user = await db.get_or_create_user(interaction.user.id)
        await db.change_coins_by_user_dbid(user['id'], gain)
        pet['xp'] += 10
        await db.update_pet(pet)
        await interaction.followup.send(f"You played with {pet['name']}: happiness up and earned {gain} coins.")
    else:
        pet['happiness'] = clamp(pet['happiness'] + random.randint(3, 8))
        pet['energy'] = clamp(pet['energy'] - random.randint(7, 12))
        pet['xp'] += 4
        await db.update_pet(pet)
        await interaction.followup.send(f"You played with {pet['name']}: a little happiness gained.")

@bot.tree.command(name="sleep")
@app_commands.describe(minutes="minutes of sleep (simulated)")
async def sleep(interaction: discord.Interaction, minutes: int = 30):
    await interaction.response.defer()
    await db.init_db_pool()
    pet = await db.get_pet_by_owner_discord(interaction.user.id)
    if not pet:
        await interaction.followup.send("No pet.")
        return
    energy_gain = min(100 - pet['energy'], int(minutes * 1.5))
    pet['energy'] = clamp(pet['energy'] + energy_gain)
    pet['hunger'] = clamp(pet['hunger'] - int(minutes * 0.2))
    pet['happiness'] = clamp(pet['happiness'] + int(minutes * 0.5))
    pet['last_tick'] = datetime.now(timezone.utc)
    await db.update_pet(pet)
    await interaction.followup.send(f"{pet['name']} slept: Energy +{energy_gain}, Hunger -{int(minutes*0.2)}")

# Challenge / duel commands (simplified)
@bot.tree.command(name="challenge")
@app_commands.describe(target="Member to challenge")
async def challenge(interaction: discord.Interaction, target: discord.Member):
    await interaction.response.defer()
    await db.init_db_pool()
    challenger_pet = await db.get_pet_by_owner_discord(interaction.user.id)
    target_pet = await db.get_pet_by_owner_discord(target.id)
    if not challenger_pet or not target_pet:
        await interaction.followup.send("Both players must have pets to duel.")
        return
    if challenger_pet['id'] == target_pet['id']:
        await interaction.followup.send("You can't challenge your own pet.")
        return
    cid = await db.create_challenge(challenger_pet['id'], target_pet['id'])
    try:
        await target.send(f"You have been challenged by {interaction.user.display_name}! Accept with `/accept {cid}` or decline with `/decline {cid}`.")
    except:
        pass
    await interaction.followup.send(f"Challenge #{cid} sent to {target.display_name}.")

@bot.tree.command(name="accept")
@app_commands.describe(challenge_id="challenge id")
async def accept(interaction: discord.Interaction, challenge_id: int):
    await interaction.response.defer()
    await db.init_db_pool()
    chal = await db.get_challenge(challenge_id)
    if not chal or chal['status'] != 'pending':
        await interaction.followup.send("No pending challenge found.")
        return
    target_pet = await db.get_pet_by_owner_discord(interaction.user.id)
    if not target_pet or target_pet['id'] != chal['target_pet']:
        await interaction.followup.send("You are not the target of this challenge.")
        return
    await db.set_challenge_status(challenge_id, 'accepted')
    # fetch pets and simulate duel (synchronous-ish)
    from random import randint
    p1 = await db.get_pet_by_id(chal['challenger_pet'])
    p2 = await db.get_pet_by_id(chal['target_pet'])
    # Basic duel logic (same as earlier): compute simple stats
    def compute(p):
        # naive: hp = base health + level*5, atk = level*2 + happiness/20
        return {"hp": p['health'] + p['level']*5, "atk": p['level']*2 + p['happiness']//20, "def": p['level'] + p['hunger']//30}
    s1 = compute(p1); s2 = compute(p2)
    turn = 0
    hp1, hp2 = s1['hp'], s2['hp']
    while hp1 > 0 and hp2 > 0 and turn < 25:
        if turn % 2 == 0:
            dmg = max(1, s1['atk'] - s2['def']//2 + random.randint(-3,5))
            hp2 -= dmg
        else:
            dmg = max(1, s2['atk'] - s1['def']//2 + random.randint(-3,5))
            hp1 -= dmg
        turn += 1
    if hp1 >= hp2:
        winner, loser = p1, p2
    else:
        winner, loser = p2, p1
    # apply consequences
    winner['xp'] += 30 + random.randint(0,20)
    await db.change_coins_by_user_dbid(winner['owner_id'], 10)
    loser['happiness'] = clamp(loser['happiness'] - random.randint(8,18))
    loser['health'] = clamp(loser['health'] - random.randint(5,20))
    loser['energy'] = clamp(loser['energy'] - random.randint(5,20))
    winner, _ = await maybe_level_up(winner)
    await db.update_pet(winner); await db.update_pet(loser)
    await interaction.followup.send(f"**{winner['name']}** won the duel! (owner: <@{(await db.get_or_create_user_by_dbid(winner['owner_id']) )['discord_id']}>)")

# ---------- run ----------
if __name__ == "__main__":
    # quick fix: add some missing helper wrappers used above if not present in db module
    if not hasattr(db, "get_or_create_user_by_dbid"):
        async def get_or_create_user_by_dbid(user_db_id:int):
            async with db.pool.acquire() as conn:
                return await conn.fetchrow("SELECT id, discord_id, coins FROM users WHERE id=$1", user_db_id)
        db.get_or_create_user_by_dbid = get_or_create_user_by_dbid

    loop = asyncio.get_event_loop()
    loop.run_until_complete(db.init_db_pool())
    loop.run_until_complete(fetch_and_store_champions())  # refresh champion roster before start
    bot.run(DISCORD_TOKEN)
