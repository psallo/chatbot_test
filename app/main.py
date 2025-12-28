import ollama
import asyncio
import httpx
from fastapi import FastAPI, Request, HTTPException
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from redis.asyncio import Redis
import json


app = FastAPI()

REDIS_URL = "redis://localhost:6379"
app.state.redis = None

MODEL = "gemma3:4b"
OLLAMA_BASE_URL = "http://localhost:11434"

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

# 앱 시작 시 모델 미리 로드 (preload)
@app.on_event("startup")
async def preload_model():
    try:
        # 빈 프롬프트로 모델 로드 + 영구 유지
        await ollama.AsyncClient().generate(
            model=MODEL,
            prompt=" ",  # 빈 프롬프트 (또는 "preload" 같은 더미 텍스트)
            keep_alive=-1  # -1: 영구적으로 메모리에 유지
        )
        print(f"{MODEL} 모델이 미리 로드되었습니다. (메모리에 영구 유지)")

        app.state.redis = Redis.from_url(url=REDIS_URL, decode_responses=True)
        # decode_responses=True --> 바이트스트림으로 도착한 데이터 utf-8로 자동으로 변환
        pong = await app.state.redis.ping()
        print("Redis ping:", pong)
        print(f"{REDIS_URL}로 Redis서버 미리 연결됨.")

    except Exception as e:
        print(f"모델 preload 실패 또는 Redis연결 실패 : {e}")

# fastapi서버가 종료(재부팅)되었을 때 자동 호출됨.
@app.on_event("shutdown")
async def shutdown_event():
    if app.state.redis:
        await app.state.redis.close()
        print("redis 연결 종료됨.....")

@app.get("/")
def root(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

class ChatRequest(BaseModel):
    message: str = "default"
    session_id: str

@app.post("/chat")
async def chat(request: ChatRequest):
    redis = app.state.redis
    if redis is None:
        return {"error": "Redis is not connected (app.state.redis is None)"}

    list = []
    prompt = f"{request.message}"
    list.append({"role": "user", "content": prompt})

    response = await ollama.AsyncClient().chat(
        model=MODEL,
        messages=list,
        keep_alive=-1
    )

    ai_message = response["message"]["content"]
    list.append({"role": "assistant", "content": ai_message})

    session_key = "chat_list:" + request.session_id
    redis = app.state.redis

    if list:
        await redis.rpush(session_key, *[json.dumps(one) for one in list])
    # print("===========")
    # print(response)
    return {"response": response["message"]["content"]}

@app.get("/chat-list/{session_id}")
async def chat_list(session_id: str):
    redis = app.state.redis
    if not redis:  # redis가 None이면
        raise HTTPException(status_code=500, detail="Redis 연결 안됨.")

    session_key = "chat_list:" + session_id

    list_json = await redis.lrange(session_key, 0, -1)
    list = [json.loads(msg) for msg in list_json]
    return {"list": list}
