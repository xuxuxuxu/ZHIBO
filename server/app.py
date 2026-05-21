import json
import uuid
import hashlib
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import requests as http_requests
from flask import Flask, request, jsonify, redirect, session, make_response
from flask_cors import CORS

app = Flask(__name__)
app.secret_key = 'zhibo-secret-key-2026'
CORS(app, supports_credentials=True)

# ── 微信 OAuth 配置 ───────────────────────────────────────────────────────
WECHAT_APPID = 'wxe7481675fb3f8cc6'
WECHAT_SECRET = 'f71571737e0402bcbd66dfd6c65dcf5d'
WECHAT_REDIRECT_URI = 'http://xray.flytray.com/auth/callback'

DATA_FILE = Path(__file__).parent / "data.json"


# ── helpers ──────────────────────────────────────────────────────────────────

def load_data():
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def get_token(data):
    """密码的 md5 作为固定 token"""
    return hashlib.md5(data["password"].encode()).hexdigest()


def verify_token(req):
    """验证请求中的 Bearer token，返回 (是否通过, data)"""
    auth = req.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return False, None
    data = load_data()
    if auth[7:] != get_token(data):
        return False, None
    return True, data


# ── 前端直播页接口 ───────────────────────────────────────────────────────────

@app.route("/api/config", methods=["GET"])
def api_config():
    """根据当前时间判断应播放哪个视频"""
    data = load_data()
    now = datetime.now()
    now_ts = now.timestamp()

    for v in data["videos"]:
        start = datetime.fromisoformat(v["start_time"])
        end_ts = start.timestamp() + v["duration"]
        if start.timestamp() <= now_ts < end_ts:
            offset = now_ts - start.timestamp()
            # 按 video_id 过滤互动配置：匹配当前视频 id 或 video_id 为空/null/0
            video_id = v["id"]
            filtered = [
                i for i in data.get("interactions", [])
                if i.get("video_id") in (None, "", 0) or i.get("video_id") == video_id
            ]
            return jsonify({
                "video_url": v["url"],
                "offset_seconds": offset,
                "is_default": False,
                "interactions": filtered,
            })

    # 没有命中，返回默认视频
    # 默认视频只返回 video_id 为空/null/0 的互动配置
    filtered = [
        i for i in data.get("interactions", [])
        if i.get("video_id") in (None, "", 0)
    ]

    # 查找最近一个未来的视频，返回其 start_time 作为 next_start_time
    future_videos = [
        v for v in data["videos"]
        if datetime.fromisoformat(v["start_time"]).timestamp() > now_ts
    ]
    resp = {
        "video_url": data["default_video"],
        "offset_seconds": 0,
        "is_default": True,
        "interactions": filtered,
    }
    if future_videos:
        next_video = min(future_videos, key=lambda v: datetime.fromisoformat(v["start_time"]).timestamp())
        resp["next_start_time"] = next_video["start_time"]
    return jsonify(resp)


# ── 登录 ────────────────────────────────────────────────────────────────────

@app.route("/api/login", methods=["POST"])
def api_login():
    body = request.get_json(force=True)
    password = body.get("password", "")
    data = load_data()
    if password != data["password"]:
        return jsonify({"success": False, "message": "密码错误"}), 401
    return jsonify({"success": True, "token": get_token(data)})


# ── 视频管理 ────────────────────────────────────────────────────────────────

@app.route("/api/videos", methods=["GET"])
def api_get_videos():
    ok, data = verify_token(request)
    if not ok:
        return jsonify({"message": "未授权"}), 401
    return jsonify(data["videos"])


@app.route("/api/videos", methods=["POST"])
def api_add_video():
    ok, data = verify_token(request)
    if not ok:
        return jsonify({"message": "未授权"}), 401

    body = request.get_json(force=True)
    video = {
        "id": str(uuid.uuid4()),
        "name": body.get("name", ""),
        "url": body.get("url", ""),
        "start_time": body.get("start_time", ""),
        "duration": body.get("duration", 0),
    }
    data["videos"].append(video)
    save_data(data)
    return jsonify(video), 201


@app.route("/api/videos/<video_id>", methods=["PUT"])
def api_update_video(video_id):
    ok, data = verify_token(request)
    if not ok:
        return jsonify({"message": "未授权"}), 401

    body = request.get_json(force=True)
    for v in data["videos"]:
        if v["id"] == video_id:
            v["name"] = body.get("name", v["name"])
            v["url"] = body.get("url", v["url"])
            v["start_time"] = body.get("start_time", v["start_time"])
            v["duration"] = body.get("duration", v["duration"])
            save_data(data)
            return jsonify(v)

    return jsonify({"message": "视频未找到"}), 404


@app.route("/api/videos/<video_id>", methods=["DELETE"])
def api_delete_video(video_id):
    ok, data = verify_token(request)
    if not ok:
        return jsonify({"message": "未授权"}), 401

    new_list = [v for v in data["videos"] if v["id"] != video_id]
    if len(new_list) == len(data["videos"]):
        return jsonify({"message": "视频未找到"}), 404

    data["videos"] = new_list
    save_data(data)
    return jsonify({"success": True})


# ── 默认视频 ────────────────────────────────────────────────────────────────

@app.route("/api/default_video", methods=["GET"])
def api_get_default_video():
    data = load_data()
    return jsonify({"url": data["default_video"]})


@app.route("/api/default_video", methods=["PUT"])
def api_set_default_video():
    ok, data = verify_token(request)
    if not ok:
        return jsonify({"message": "未授权"}), 401

    body = request.get_json(force=True)
    data["default_video"] = body.get("url", data["default_video"])
    save_data(data)
    return jsonify({"url": data["default_video"]})


# ── 互动弹幕管理 ──────────────────────────────────────────────────────

@app.route("/api/interactions", methods=["GET"])
def api_get_interactions():
    ok, data = verify_token(request)
    if not ok:
        return jsonify({"message": "未授权"}), 401
    return jsonify(data.get("interactions", []))


@app.route("/api/interactions", methods=["POST"])
def api_add_interaction():
    ok, data = verify_token(request)
    if not ok:
        return jsonify({"message": "未授权"}), 401

    body = request.get_json(force=True)
    interactions = data.get("interactions", [])
    # 自增 id
    max_id = max([item["id"] for item in interactions], default=0)
    interaction = {
        "id": max_id + 1,
        "video_id": body.get("video_id", None),
        "trigger_time": body.get("trigger_time", 0),
        "duration": body.get("duration", 10),
        "keywords": body.get("keywords", []),
        "mode": body.get("mode", "random"),
        "frequency": body.get("frequency", 2),
    }
    interactions.append(interaction)
    data["interactions"] = interactions
    save_data(data)
    return jsonify(interaction), 201


@app.route("/api/interactions/<int:interaction_id>", methods=["PUT"])
def api_update_interaction(interaction_id):
    ok, data = verify_token(request)
    if not ok:
        return jsonify({"message": "未授权"}), 401

    body = request.get_json(force=True)
    interactions = data.get("interactions", [])
    for item in interactions:
        if item["id"] == interaction_id:
            item["video_id"] = body.get("video_id", item.get("video_id", None))
            item["trigger_time"] = body.get("trigger_time", item["trigger_time"])
            item["duration"] = body.get("duration", item["duration"])
            item["keywords"] = body.get("keywords", item["keywords"])
            item["mode"] = body.get("mode", item["mode"])
            item["frequency"] = body.get("frequency", item["frequency"])
            save_data(data)
            return jsonify(item)

    return jsonify({"message": "互动配置未找到"}), 404


@app.route("/api/interactions/<int:interaction_id>", methods=["DELETE"])
def api_delete_interaction(interaction_id):
    ok, data = verify_token(request)
    if not ok:
        return jsonify({"message": "未授权"}), 401

    interactions = data.get("interactions", [])
    new_list = [item for item in interactions if item["id"] != interaction_id]
    if len(new_list) == len(interactions):
        return jsonify({"message": "互动配置未找到"}), 404

    data["interactions"] = new_list
    save_data(data)
    return jsonify({"success": True})


# ── 微信 OAuth 登录 ─────────────────────────────────────────────────────────

@app.route("/auth/wechat", methods=["GET"])
def auth_wechat():
    """发起微信授权"""
    state = uuid.uuid4().hex
    session['oauth_state'] = state
    redirect_uri = quote(WECHAT_REDIRECT_URI, safe='')
    url = (
        f"https://open.weixin.qq.com/connect/oauth2/authorize"
        f"?appid={WECHAT_APPID}"
        f"&redirect_uri={redirect_uri}"
        f"&response_type=code"
        f"&scope=snsapi_userinfo"
        f"&state={state}"
        f"#wechat_redirect"
    )
    return redirect(url)


@app.route("/auth/callback", methods=["GET"])
def auth_callback():
    """微信授权回调"""
    code = request.args.get('code')
    state = request.args.get('state')

    if not code:
        return jsonify({"message": "授权失败：缺少 code"}), 400

    # 用 code 换 access_token
    token_url = (
        f"https://api.weixin.qq.com/sns/oauth2/access_token"
        f"?appid={WECHAT_APPID}"
        f"&secret={WECHAT_SECRET}"
        f"&code={code}"
        f"&grant_type=authorization_code"
    )
    token_resp = http_requests.get(token_url, timeout=10)
    token_data = token_resp.json()

    if 'errcode' in token_data:
        return jsonify({"message": f"获取 access_token 失败：{token_data.get('errmsg', '')}"}), 400

    access_token = token_data['access_token']
    openid = token_data['openid']

    # 用 access_token + openid 获取用户信息
    userinfo_url = (
        f"https://api.weixin.qq.com/sns/userinfo"
        f"?access_token={access_token}"
        f"&openid={openid}"
        f"&lang=zh_CN"
    )
    user_resp = http_requests.get(userinfo_url, timeout=10)
    user_data = user_resp.json()

    if 'errcode' in user_data:
        return jsonify({"message": f"获取用户信息失败：{user_data.get('errmsg', '')}"}), 400

    # 保存用户信息到 data.json
    data = load_data()
    if 'users' not in data:
        data['users'] = []

    now = datetime.now().isoformat()
    existing = None
    for u in data['users']:
        if u['openid'] == openid:
            existing = u
            break

    if existing:
        existing['nickname'] = user_data.get('nickname', '')
        existing['avatar'] = user_data.get('headimgurl', '')
        existing['sex'] = user_data.get('sex', 0)
        existing['last_login'] = now
    else:
        data['users'].append({
            'openid': openid,
            'nickname': user_data.get('nickname', ''),
            'avatar': user_data.get('headimgurl', ''),
            'sex': user_data.get('sex', 0),
            'first_login': now,
            'last_login': now,
        })

    save_data(data)

    # 生成用户 session token
    wx_token = hashlib.md5(openid.encode()).hexdigest()

    # 设置 cookie 并 redirect 到首页
    response = make_response(redirect('/'))
    response.set_cookie('wx_token', wx_token, path='/')
    return response


@app.route("/auth/check", methods=["GET"])
def auth_check():
    """检查微信登录状态"""
    wx_token = request.cookies.get('wx_token')
    if not wx_token:
        return jsonify({"logged_in": False})

    data = load_data()
    users = data.get('users', [])
    for u in users:
        if hashlib.md5(u['openid'].encode()).hexdigest() == wx_token:
            return jsonify({
                "logged_in": True,
                "nickname": u['nickname'],
                "avatar": u['avatar'],
            })

    return jsonify({"logged_in": False})


@app.route("/api/users", methods=["GET"])
def api_get_users():
    """获取所有微信用户列表（管理接口）"""
    ok, data = verify_token(request)
    if not ok:
        return jsonify({"message": "未授权"}), 401

    users = data.get('users', [])
    result = []
    for u in users:
        result.append({
            'openid': u.get('openid', ''),
            'nickname': u.get('nickname', ''),
            'avatar': u.get('avatar', ''),
            'sex': u.get('sex', 0),
            'first_login': u.get('first_login', ''),
            'last_login': u.get('last_login', ''),
        })
    return jsonify(result)


# ── 启动 ────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
