# web_api.py
import os
import asyncio
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Template
from app import db

API_KEY = os.getenv("DASHBOARD_API_KEY", "please-change-me")

app = FastAPI(title="Tamagotchi Dashboard")

@app.on_event("startup")
async def startup():
    await db.init_db_pool()

@app.get("/", response_class=HTMLResponse)
async def index():
    html = """
    <!doctype html>
    <html>
      <head>
        <meta charset="utf-8"/>
        <title>LoL Tamagotchi Dashboard</title>
        <style>
          body { font-family: Inter, system-ui, Arial; padding: 24px; background:#0f172a; color:#e6eef8; }
          .card { background:#0b1220; padding:12px; border-radius:10px; box-shadow:0 6px 18px rgba(0,0,0,0.5); margin-bottom:10px;}
          input, button { padding:8px; border-radius:6px; border:1px solid #213; }
        </style>
      </head>
      <body>
        <h1>League Tamagotchi — Dashboard</h1>
        <p>Enter a Discord ID to view that user's pet:</p>
        <input id="did" placeholder="Discord ID"/>
        <button onclick="load()">Load</button>
        <div id="out"></div>
        <script>
          async function load(){
            const did = document.getElementById('did').value.trim();
            if(!did){ alert('enter a discord id'); return; }
            const res = await fetch('/api/pets/' + did + '?api_key=' + encodeURIComponent(prompt('dashboard api key')));
            if(res.status !== 200){ document.getElementById('out').innerText = 'Error: ' + (await res.text()); return; }
            const data = await res.json();
            document.getElementById('out').innerText = JSON.stringify(data, null, 2);
          }
        </script>
      </body>
    </html>
    """
    return HTMLResponse(html)

@app.get("/api/pets/{discord_id}")
async def api_get_pet(discord_id: int, api_key: str):
    if api_key != API_KEY:
        raise HTTPException(status_code=403, detail="Invalid API key")
    pet = await db.get_pet_by_owner_discord(discord_id)
    if not pet:
        return JSONResponse(status_code=404, content={"error": "no pet"})
    # enrich champion meta
    async with db.pool.acquire() as conn:
        champ = await conn.fetchrow("SELECT name,title,blurb,image_url FROM champions WHERE key=$1", pet['champion_key'])
    pet['champion_meta'] = dict(champ) if champ else {}
    return pet
