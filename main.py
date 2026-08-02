import os
import threading
from io import BytesIO
from dataclasses import dataclass
from datetime import datetime, timezone

import discord
from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_file
from PIL import Image
import logging

logging.basicConfig(level=logging.INFO)

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
TARGET_CHANNEL_ID = int(os.getenv("TARGET_CHANNEL_ID"))
MAX_IMAGES = int(os.getenv("MAX_IMAGES", "20"))

TARGET_SIZE = (1920, 1080)
BACKGROUND = (255, 255, 255)

app = Flask(__name__)
START_TIME = datetime.now(timezone.utc)

@dataclass
class CachedImage:
    filename: str
    author: str
    created_at: str
    jpeg_bytes: bytes

class ImageManager:
    def __init__(self, max_images):
        self.max_images = max_images
        self.images = []

    def _resize(self, raw: bytes) -> bytes:
        img = Image.open(BytesIO(raw))
        img.thumbnail(TARGET_SIZE)
        canvas = Image.new("RGB", TARGET_SIZE, BACKGROUND)
        x = (TARGET_SIZE[0]-img.width)//2
        y = (TARGET_SIZE[1]-img.height)//2
        canvas.paste(img, (x, y))
        out = BytesIO()
        canvas.save(out, "JPEG", quality=90)
        return out.getvalue()

    def add(self, filename, author, created_at, raw):
        self.images.insert(0, CachedImage(
            filename=filename,
            author=author,
            created_at=created_at.isoformat(),
            jpeg_bytes=self._resize(raw)
        ))
        self.images = self.images[:self.max_images]

    def get(self, image_id):
        if not self.images:
            return None
        idx = (image_id-1) % len(self.images)
        return self.images[idx]

manager = ImageManager(MAX_IMAGES)

intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)

async def cache_attachment(att, author, created_at):
    if not att.content_type or not att.content_type.startswith("image/"):
        return
    manager.add(att.filename, author, created_at, await att.read())

@client.event
async def on_ready():
    logging.info("Logged in as %s", client.user)
    ch = client.get_channel(TARGET_CHANNEL_ID)
    if ch is None:
        logging.error("Channel not found")
        return
    manager.images.clear()
    async for msg in ch.history(limit=50):
        if msg.author.bot:
            continue
        for att in msg.attachments:
            await cache_attachment(att, msg.author.name, msg.created_at)
            if len(manager.images) >= MAX_IMAGES:
                break
        if len(manager.images) >= MAX_IMAGES:
            break
    manager.images.reverse()
    logging.info("Cached %d images", len(manager.images))
    await ch.send(
        f"✅ 初期化完了\n"
        f"キャッシュ画像数: {len(manager.images)}枚"
    )
    
@client.event
async def on_message(message):
    if message.author.bot or message.channel.id != TARGET_CHANNEL_ID:
        return
    for att in message.attachments:
        await cache_attachment(att, message.author.name, message.created_at)
        await message.channel.send("画像を受信しました。")

@app.route("/")
def root():
    return jsonify({
        "start_time": START_TIME.isoformat(),
        "cached_images": len(manager.images)
    })

@app.route("/api/list")
def api_list():
    return jsonify([
        {
            "id": i+1,
            "filename": img.filename,
            "author": img.author,
            "created_at": img.created_at
        }
        for i, img in enumerate(manager.images)
    ])

@app.route("/api/image")
def api_image():
    try:
        image_id = int(request.args.get("id", "1"))
    except ValueError:
        return jsonify({"error":"invalid id"}),400
    img = manager.get(image_id)
    if img is None:
        return jsonify({"error":"no image"}),404
    return send_file(
        BytesIO(img.jpeg_bytes),
        mimetype="image/jpeg",
        download_name=img.filename
    )

def run_discord():
    client.run(DISCORD_TOKEN)

if __name__ == "__main__":
    threading.Thread(target=run_discord, daemon=True).start()
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "10000")))