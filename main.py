import os
import uuid
import shutil
from datetime import datetime

from fastapi import FastAPI, Request, Form, File, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from sqlalchemy import create_engine, Column, Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.orm import DeclarativeBase, Session, relationship, joinedload

DATABASE_URL = "sqlite:///./blog.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id       = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String, nullable=False, unique=True)
    password = Column(String, nullable=False)
    bio      = Column(Text, default="")
    avatar   = Column(String, default="")

    posts = relationship("Post", back_populates="author", cascade="all, delete-orphan")


class Post(Base):
    __tablename__ = "posts"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    user_id    = Column(Integer, ForeignKey("users.id"), nullable=False)
    title      = Column(String, nullable=False)
    content    = Column(Text, nullable=False)
    image      = Column(String, default="")
    created_at = Column(DateTime, default=datetime.utcnow)

    author = relationship("User", back_populates="posts")


Base.metadata.create_all(bind=engine)

app = FastAPI()
app.add_middleware(SessionMiddleware, secret_key="super-secret-key-change-in-prod")

os.makedirs("uploads", exist_ok=True)
os.makedirs("static", exist_ok=True)

app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")
app.mount("/static", StaticFiles(directory="static"), name="static")

templates = Jinja2Templates(directory="templates")


def current_user(request: Request):
    return request.session.get("user_id")


def ctx(request: Request, **kwargs):
    kwargs["session_user_id"] = request.session.get("user_id")
    kwargs["session_username"] = request.session.get("username")
    return kwargs


def post_to_dict(post: Post) -> dict:
    return {
        "id":         post.id,
        "user_id":    post.user_id,
        "title":      post.title,
        "content":    post.content,
        "image":      post.image,
        "created_at": str(post.created_at) if post.created_at else "",
        "username":   post.author.username if post.author else "",
        "avatar":     post.author.avatar   if post.author else "",
    }


def user_to_dict(user: User) -> dict:
    return {
        "id":       user.id,
        "username": user.username,
        "bio":      user.bio,
        "avatar":   user.avatar,
    }


@app.get("/", response_class=HTMLResponse)
async def index():
    return RedirectResponse("/feed")


@app.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    return templates.TemplateResponse(request, "auth.html", ctx(request, error=None, mode="register"))


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse(request, "auth.html", ctx(request, error=None, mode="login"))


@app.post("/register")
async def register(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
):
    with Session(engine) as db:
        existing = db.query(User).filter(User.username == username).first()
        if existing:
            return templates.TemplateResponse(request, "auth.html", ctx(request, error="Имя уже занято", mode="register"))
        user = User(username=username, password=password)
        db.add(user)
        db.commit()
        db.refresh(user)
        request.session["user_id"] = user.id
        request.session["username"] = user.username
    return RedirectResponse("/profile", status_code=303)


@app.post("/login")
async def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
):
    with Session(engine) as db:
        user = db.query(User).filter(User.username == username, User.password == password).first()
        if not user:
            return templates.TemplateResponse(request, "auth.html", ctx(request, error="Неверный логин или пароль", mode="login"))
        request.session["user_id"] = user.id
        request.session["username"] = user.username
    return RedirectResponse("/profile", status_code=303)


@app.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)


@app.get("/profile", response_class=HTMLResponse)
async def profile(request: Request):
    user_id = current_user(request)
    if not user_id:
        return RedirectResponse("/")
    with Session(engine) as db:
        user = db.query(User).filter(User.id == user_id).first()
        posts_raw = (
            db.query(Post)
            .options(joinedload(Post.author))
            .filter(Post.user_id == user_id)
            .order_by(Post.created_at.desc())
            .all()
        )
        user_dict = user_to_dict(user)
        posts = [post_to_dict(p) for p in posts_raw]
    return templates.TemplateResponse(request, "profile.html", ctx(request, user=user_dict, posts=posts))


@app.post("/profile/update")
async def update_profile(
    request: Request,
    bio: str = Form(""),
    avatar: UploadFile = File(None),
):
    user_id = current_user(request)
    if not user_id:
        return RedirectResponse("/")
    with Session(engine) as db:
        user = db.query(User).filter(User.id == user_id).first()
        if avatar and avatar.filename:
            ext = avatar.filename.rsplit(".", 1)[-1]
            fname = f"avatar_{user_id}_{uuid.uuid4().hex[:8]}.{ext}"
            with open(f"uploads/{fname}", "wb") as f:
                shutil.copyfileobj(avatar.file, f)
            user.avatar = fname
        user.bio = bio
        db.commit()
    return RedirectResponse("/profile", status_code=303)


@app.get("/post/create", response_class=HTMLResponse)
async def create_post_page(request: Request):
    if not current_user(request):
        return RedirectResponse("/")
    return templates.TemplateResponse(request, "create_post.html", ctx(request, error=None))


@app.post("/post/create")
async def create_post(
    request: Request,
    title: str = Form(...),
    content: str = Form(...),
    image: UploadFile = File(None),
):
    user_id = current_user(request)
    if not user_id:
        return RedirectResponse("/")
    image_path = ""
    if image and image.filename:
        ext = image.filename.rsplit(".", 1)[-1]
        fname = f"post_{uuid.uuid4().hex}.{ext}"
        with open(f"uploads/{fname}", "wb") as f:
            shutil.copyfileobj(image.file, f)
        image_path = fname
    with Session(engine) as db:
        post = Post(user_id=user_id, title=title, content=content, image=image_path)
        db.add(post)
        db.commit()
    return RedirectResponse("/feed", status_code=303)


@app.post("/post/delete")
async def delete_post(request: Request, post_id: int = Form(...)):
    user_id = current_user(request)
    if not user_id:
        return RedirectResponse("/")
    with Session(engine) as db:
        post = db.query(Post).filter(Post.id == post_id, Post.user_id == user_id).first()
        if post:
            if post.image:
                try:
                    os.remove(f"uploads/{post.image}")
                except OSError:
                    pass
            db.delete(post)
            db.commit()
    return RedirectResponse("/profile", status_code=303)


@app.get("/feed", response_class=HTMLResponse)
async def feed(request: Request):
    with Session(engine) as db:
        posts_raw = (
            db.query(Post)
            .options(joinedload(Post.author))
            .order_by(Post.created_at.desc())
            .all()
        )
        posts = [post_to_dict(p) for p in posts_raw]
    user_id = current_user(request)
    return templates.TemplateResponse(request, "feed.html", ctx(request, posts=posts, current_user_id=user_id))