import os
import requests
import time
import urllib.parse
from celery import Celery
from dotenv import load_dotenv
import cloudinary
import cloudinary.uploader
from models import db, User, Generation
from flask import Flask

load_dotenv()

# --- 🛰️ CELERY CONFIG ---
CELERY_BROKER = os.getenv("REDIS_URL", "redis://localhost:6379/0")
celery = Celery("zlm_tasks", broker=CELERY_BROKER, backend=CELERY_BROKER)

# --- ☁️ CLOUDINARY CONFIG ---
cloudinary.config(
    cloud_name=os.getenv("CLOUDINARY_CLOUD_NAME"),
    api_key=os.getenv("CLOUDINARY_API_KEY"),
    api_secret=os.getenv("CLOUDINARY_API_SECRET")
)

# Function to create a minimal Flask app for context
def create_app():
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv("DATABASE_URL")
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(app)
    return app

flask_app = create_app()

@celery.task(bind=True)
def run_generation_task(self, user_id, prompt, ratio, gen_type, image_url=None):
    """Background task for Pollinations generation + Cloudinary storage."""
    
    with flask_app.app_context():
        try:
            # 1. Update status to IN_PROGRESS
            print(f"[Celery] Starting {gen_type} task for user {user_id}: {prompt}")
            
            # Pollinations Logic
            encoded_prompt = urllib.parse.quote(prompt)
            api_key = os.getenv("POLLINATIONS_API_KEY")
            headers = {"Authorization": f"Bearer {api_key}"}
            
            if gen_type == 'image':
                width, height = 1024, 1024
                if ratio == '16:9': width, height = 1280, 720
                elif ratio == '9:16': width, height = 720, 1280
                
                url = f"https://gen.pollinations.ai/image/{encoded_prompt}?model=flux&width={width}&height={height}&nologo=true"
                response = requests.get(url, headers=headers, timeout=60)
            else:
                # Video Logic
                url = f"https://gen.pollinations.ai/video/{encoded_prompt}?model=ltx-2&aspectRatio={ratio}&duration=5"
                if image_url: url += f"&image={urllib.parse.quote(image_url)}"
                response = requests.get(url, headers=headers, timeout=600)

            if response.status_code != 200:
                raise Exception(f"API Error {response.status_code}: {response.text}")

            # 2. Upload to Cloudinary (Commercial Persistent Storage)
            print(f"[Celery] Uploading result to Cloudinary...")
            upload_result = cloudinary.uploader.upload(
                response.content,
                resource_type="auto",
                folder="zlm_generations",
                public_id=f"{gen_type}_{int(time.time())}"
            )
            
            secure_url = upload_result.get("secure_url")

            # 3. Save to PostgreSQL Database
            new_gen = Generation(
                user_id=user_id,
                type=gen_type,
                prompt=prompt,
                file_url=secure_url,
                aspect_ratio=ratio,
                status='completed'
            )
            db.session.add(new_gen)
            db.session.commit()
            
            print(f"[Celery] Task Success. URL: {secure_url}")
            return {"status": "success", "url": secure_url, "type": gen_type, "prompt": prompt}

        except Exception as e:
            print(f"[Celery] Task Failed: {str(e)}")
            return {"status": "failed", "error": str(e)}
