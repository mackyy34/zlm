import os
from datetime import datetime
from dotenv import load_dotenv
from flask import Flask, request, jsonify, url_for, session, redirect, send_from_directory
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from authlib.integrations.flask_client import OAuth
import requests
import urllib.parse
from models import db, User, Generation
from tasks import run_generation_task

# 1. Initialize Environment
load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "prod_secret_123")

# 2. Database & Migrations
app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv("DATABASE_URL")
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db.init_app(app)
migrate = Migrate(app, db)

# 3. Authentication & Sessions
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login"

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

oauth = OAuth(app)
google = oauth.register(
    name='google',
    client_id=os.getenv("GOOGLE_CLIENT_ID"),
    client_secret=os.getenv("GOOGLE_CLIENT_SECRET"),
    access_token_url='https://accounts.google.com/o/oauth2/token',
    access_token_params=None,
    authorize_url='https://accounts.google.com/o/oauth2/auth',
    authorize_params=None,
    api_base_url='https://www.googleapis.com/oauth2/v1/',
    userinfo_endpoint='https://openidconnect.googleapis.com/v1/userinfo',
    client_kwargs={'scope': 'openid email profile'},
    server_metadata_url='https://accounts.google.com/.well-known/openid-configuration'
)

# 4. Security & CORS
CORS(app)
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=["200 per day", "50 per hour"],
    storage_uri=os.getenv("REDIS_URL")
)

# --- 🚀 AUTH ROUTES ---

@app.route('/api/auth/login')
def login():
    redirect_uri = url_for('auth_callback', _external=True)
    return google.authorize_redirect(redirect_uri)

@app.route('/api/auth/callback')
def auth_callback():
    token = google.authorize_access_token()
    user_info = google.get('userinfo').json()
    
    # Check if user exists or create
    user = User.query.filter_by(google_id=user_info['id']).first()
    if not user:
        user = User(
            google_id=user_info['id'],
            email=user_info['email'],
            name=user_info.get('name'),
            avatar=user_info.get('picture')
        )
        db.session.add(user)
        db.session.commit()
    
    login_user(user, remember=True)
    return redirect('/')

@app.route('/api/auth/logout')
def logout():
    logout_user()
    return redirect('/')

@app.route('/api/auth/status')
def auth_status():
    if current_user.is_authenticated:
        return jsonify({
            "authenticated": True,
            "user": {
                "name": current_user.name,
                "email": current_user.email,
                "avatar": current_user.avatar
            }
        })
    return jsonify({"authenticated": False})

# --- 🎨 GENERATION (SaaS Logic) ---

@app.route('/api/generate', methods=['POST'])
@login_required
@limiter.limit("10 per minute")
def generate():
    data = request.json
    prompt = data.get('prompt', '')
    ratio = data.get('aspectRatio', '1:1')
    gen_type = data.get('type', 'image')
    image_url = data.get('image', '')

    if not prompt or len(prompt) > 500:
        return jsonify({"success": False, "error": "Invalid prompt length (max 500)."}), 400

    # Track usage (Unlimited for early access)
    current_user.daily_generations += 1
    current_user.last_generation_reset = datetime.utcnow()
    db.session.commit()

    task = run_generation_task.delay(current_user.id, prompt, ratio, gen_type, image_url)
    return jsonify({"success": True, "task_id": task.id})

@app.route('/api/tasks/<task_id>')
@login_required
def get_task_status(task_id):
    from tasks import celery
    result = celery.AsyncResult(task_id)
    if result.ready():
        return jsonify({"status": "completed", "data": result.result})
    return jsonify({"status": "pending"})

@app.route('/api/history')
@login_required
def get_user_history():
    history = Generation.query.filter_by(user_id=current_user.id).order_by(Generation.timestamp.desc()).all()
    return jsonify({
        "success": True,
        "history": [{
            "id": g.id, "type": g.type, "prompt": g.prompt, "url": g.file_url, "timestamp": g.timestamp.isoformat()
        } for g in history]
    })

# --- 🤖 ZLM HELPER BACKEND ---

ZLM_SYSTEM_PROMPT = """You are ZLM-V2, the elite AI companion for the ZLM-AI ecosystem. 🛸

━━━━ PLATFORM ECOSYSTEM ━━━━
- [home]: The gateway. High-end showcases and core vision.
- [generate]: The Studio. Currently active with Flux Image Generation. Video is in internal testing.
- [tools]: The Directory. 100+ curated free AI resources.
- [prompts]: The Vault. Engineering-grade JSON prompt structures.
- [pdf]: The Archive. Currently a guide for Discord-based PDF rewards. Fully automated analysis is coming soon.
- [pricing]: The Beta Promise. 100% Free for early adopters.
- [community]: The Network. Official Discord and socials.

━━━━ INTELLIGENCE GUIDELINES ━━━━
- STATUS: Everything is LIVE except for In-App Video and In-App PDF analysis, which are being finalized.
- REDIRECTS: Use [REDIRECT:section_id] ONLY if the user explicitly agrees to a jump.
- TONE: Professional, futuristic, and efficient. 1-2 sentences maximum.
- CONTEXT: You are aware of the user's name if they are logged in.

━━━━ REDIRECT IDS ━━━━
Valid IDs: home, generate, tools, prompts, pdf, pricing, community."""

@app.route('/api/chat', methods=['POST'])
def chat():
    data = request.json
    messages = data.get('messages', [])
    cleaned_messages = [m for m in messages if m.get('role') in ['user', 'assistant']]
    while cleaned_messages and cleaned_messages[0].get('role') != 'user':
        cleaned_messages.pop(0)

    if not cleaned_messages:
        return jsonify({"error": "No user message found"}), 400

    cleaned_messages[0]["content"] = ZLM_SYSTEM_PROMPT + "\n\n" + cleaned_messages[0]["content"]
    if current_user.is_authenticated:
        cleaned_messages[0]["content"] += f"\n\n[USER INFO]: Active user is {current_user.name}."

    headers = {
        "Authorization": f"Bearer {os.getenv('POLLINATIONS_API_KEY')}",
        "Content-Type": "application/json"
    }

    try:
        response = requests.post(
            os.getenv("POLLINATIONS_URL"),
            headers=headers,
            json={
                "model": os.getenv("CHAT_MODEL", "nova-fast"),
                "messages": cleaned_messages,
                "cache": False
            },
            timeout=25
        )
        return jsonify(response.json())
    except Exception:
        return jsonify({"error": "Something went wrong"}), 500

# --- 🏠 STATIC SERVING ---

@app.route('/')
def index():
    return send_from_directory('.', 'index.html')

@app.route('/terms')
def terms():
    return send_from_directory('.', 'terms.html')

@app.route('/privacy')
def privacy():
    return send_from_directory('.', 'privacy.html')

@app.route('/<path:path>')
def base_static(path):
    return send_from_directory('.', path)

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=True, port=5000)
