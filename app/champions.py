# app/champions.py
import os
import httpx
from app import db

DD_VERSIONS = "https://ddragon.leagueoflegends.com/api/versions.json"
DD_CHAMPION_JSON = "https://ddragon.leagueoflegends.com/cdn/{version}/data/en_US/champion.json"
DD_CHAMPION_IMG = "https://ddragon.leagueoflegends.com/cdn/{version}/img/champion/{file}"

async def fetch_and_store_champions():
    async with httpx.AsyncClient(timeout=20.0) as client:
        r = await client.get(DD_VERSIONS)
        r.raise_for_status()
        versions = r.json()
        latest = versions[0]
        j = await client.get(DD_CHAMPION_JSON.format(version=latest))
        j.raise_for_status()
        data = j.json()["data"]
        for key, entry in data.items():
            name = entry.get("name")
            title = entry.get("title", "")
            blurb = entry.get("blurb", "")
            tags = entry.get("tags", [])
            img_file = entry.get("image", {}).get("full")
            image_url = DD_CHAMPION_IMG.format(version=latest, file=img_file) if img_file else ""
            await db.upsert_champion(key, name, title, blurb, tags, image_url)
