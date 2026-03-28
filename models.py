from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from datetime import datetime

db = SQLAlchemy()

class User(UserMixin, db.Model):
    __tablename__ = 'users'
    
    id = db.Column(db.Integer, primary_key=True)
    google_id = db.Column(db.String(100), unique=True, nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    name = db.Column(db.String(100))
    avatar = db.Column(db.String(255))
    
    # Relationships
    generations = db.relationship('Generation', backref='owner', lazy=True)
    
    # 💸 Usage Quotas
    daily_generations = db.Column(db.Integer, default=0)
    last_generation_reset = db.Column(db.DateTime, default=datetime.utcnow)

class Generation(db.Model):
    __tablename__ = 'generations'
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    
    type = db.Column(db.String(20)) # 'image' or 'video'
    prompt = db.Column(db.Text, nullable=False)
    file_url = db.Column(db.String(255), nullable=False) # Cloudinary URL
    
    # Metadata
    aspect_ratio = db.Column(db.String(10))
    timestamp = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    
    # SaaS Status
    status = db.Column(db.String(20), default='completed') # 'pending', 'completed', 'failed'
