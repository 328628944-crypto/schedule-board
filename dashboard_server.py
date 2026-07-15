"""
武总日程动态看板 v2 - 全员版
支持所有领导会议 + 实时同步 + 筛选视图
"""

import json, uuid
from datetime import datetime, date, time, timedelta
from pathlib import Path
from typing import Optional
import asyncio

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.middleware.cors import CORSMiddleware
import uvicorn

BASE_DIR = Path(__file__).parent
DATA_FILE  = BASE_DIR / "schedule-data.json"
TRAVEL_FILE = BASE_DIR / "travel-data.json"

# 高风险作业数据文件
HIGHRISK_DATA_FILE = BASE_DIR / "highrisk-data.json"
HIGHRISK_CONFIG_FILE = BASE_DIR / "highrisk-config.json"

# 初始化高风险作业数据文件
def init_highrisk_files():
    if not HIGHRISK_DATA_FILE.exists():
        with open(HIGHRISK_DATA_FILE, 'w', encoding='utf-8') as f:
            json.dump({"records": [], "version": 1}, f, ensure_ascii=False, indent=2)
    if not HIGHRISK_CONFIG_FILE.exists():
        with open(HIGHRISK_CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump({
                "dingtalk_webhook": "",
                "dingtalk_secret": "",
                "auto_push_time": "08:30",
                "last_push_date": ""
            }, f, ensure_ascii=False, indent=2)

init_highrisk_files()

# ── 领导颜色 ─────────────────────────────────────────────────
LEADER_COLORS = {
    "武方杰":  ("#667eea", "#764ba2", "武方杰"),
    "裴红伟":  ("#f5576c", "#f093fb", "裴红伟"),
    "陈广":    ("#00c853", "#4facfe", "陈广"),
    "施波":    ("#43e97b", "#38f9d7", "施波"),
    "孟庆军":  ("#ff9800", "#ffb74d", "孟庆军"),
    "吴显东":  ("#9c27b0", "#ce93d8", "吴显东"),
    "张春雷":  ("#e91e63", "#f48fb1", "张春雷"),
    "李明钢":  ("#00838f", "#4dd0e1", "李明钢"),
    "沈玉文":  ("#3f51b5", "#7986cb", "沈玉文"),
    "总经理部":  ("#607d8b", "#90a4ae", "总经理部"),
}
DEFAULT_COLOR = ("#9e9e9e", "#bdbdbd", "其他")

# 标准领导名单(用于自动归档)
STANDARD_LEADERS = {"孟庆军", "张春雷", "施波", "李明钢", "裴红伟", "陈广", "吴显东", "沈玉文", "武方杰"}

# 领导名称映射(自动归档)
LEADER_NAME_MAP = {
    "武方杰": "武方杰", "裴红伟": "裴红伟", "陈广": "陈广",
    "施波": "施波", "孟庆军": "孟庆军", "吴显东": "吴显东",
    "张春雷": "张春雷", "沈玉文": "沈玉文",
    "李明钢": "李明钢",
}

def normalize_leader_name(name: str) -> str:
    """自动归档:将输入名称归一化为标准领导名"""
    if not name:
        return name
    name = name.strip()
    # 直接匹配映射
    if name in LEADER_NAME_MAP:
        return LEADER_NAME_MAP[name]
    # 如果已经是标准名,直接返回
    if name in STANDARD_LEADERS:
        return name
    # 尝试去掉"总"后匹配
    for std in STANDARD_LEADERS:
        base = std.rstrip('总')
        if name == base:
            return std
    return name

def normalize_meeting_leaders(meeting: dict) -> dict:
    """归一化会议中的所有领导名称"""
    if 'attendees' in meeting and meeting['attendees']:
        meeting['attendees'] = [normalize_leader_name(a) for a in meeting['attendees']]
    if 'primary_leader' in meeting and meeting['primary_leader']:
        meeting['primary_leader'] = normalize_leader_name(meeting['primary_leader'])
    return meeting

def normalize_leader_name(name: str) -> str:
    """自动归档:将输入名称归一化为标准领导名"""
    if not name:
        return name
    name = name.strip()
    # 直接匹配映射
    if name in LEADER_NAME_MAP:
        return LEADER_NAME_MAP[name]
    # 如果已经是标准名,直接返回
    if name in STANDARD_LEADERS:
        return name
    # 尝试去掉"总"后匹配
    for std in STANDARD_LEADERS:
        base = std.rstrip('总')
        if name == base:
            return std
    return name

def get_leader_color(name: str) -> tuple:
    for key in LEADER_COLORS:
        if key in name:
            return LEADER_COLORS[key]
    return DEFAULT_COLOR

# ── 辅助 ────────────────────────────────────────────────────
DAY_NAMES = ["周一","周二","周三","周四","周五","周六","周日"]

def today_info():
    d = date.today()
    return {"date": d.isoformat(), "day_cn": DAY_NAMES[d.weekday()], "weekday": d.weekday()}

def parse_time(t: str) -> datetime:
    h, m = map(int, t.split(":"))
    return datetime.combine(date.today(), time(h, m))

def meeting_status(meeting: dict) -> str:
    now = datetime.now()
    try:
        h, m = map(int, meeting.get("time","00:00").split(":"))
    except:
        return "upcoming"
    dur = meeting.get("duration", 60)
    # 使用会议实际日期,而不是今天
    meeting_date = meeting.get("date", "")
    try:
        d = datetime.strptime(meeting_date, "%Y-%m-%d").date() if meeting_date else date.today()
    except:
        d = date.today()
    start = datetime.combine(d, time(h, m))
    end_h, end_m = divmod(h*60+m+dur, 60)
    end = start.replace(hour=end_h%24, minute=end_m)
    if now < start: return "upcoming"
    if now > end:    return "past"
    return "now"

def load_data():
    if not DATA_FILE.exists():
        return {"meetings": [], "version": 1}
    with open(DATA_FILE, encoding="utf-8") as f:
        return json.load(f)

def save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def broadcast(event: dict):
    for q in list(sse_clients):
        asyncio.get_event_loop().create_task(q.put(event))

# ── 出差数据管理 ────────────────────────────────────────────
def load_travel_data():
    """加载出差数据"""
    if not TRAVEL_FILE.exists():
        return {"travels": [], "version": 1}
    with open(TRAVEL_FILE, encoding="utf-8") as f:
        return json.load(f)

def save_travel_data(data):
    """保存出差数据"""
    with open(TRAVEL_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def broadcast_travel(event: dict):
    """广播出差数据变更"""
    for q in list(sse_clients):
        asyncio.get_event_loop().create_task(q.put(event))

# ── SSE ─────────────────────────────────────────────────────
sse_clients: set[asyncio.Queue] = set()

# ── REST API ────────────────────────────────────────────────
app = FastAPI(title="广利核日程看板")

# 挂载静态文件目录
from fastapi.staticfiles import StaticFiles
app.mount("/public", StaticFiles(directory=BASE_DIR / "backgrounds"), name="public")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

@app.get("/api/events")
async def events():
    q: asyncio.Queue = asyncio.Queue()
    sse_clients.add(q)
    try:
        async def stream():
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=30)
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield f"data: {json.dumps({'type':'ping'})}\n\n"
    finally:
        sse_clients.discard(q)

@app.get("/api/schedule")
def api_schedule(filter_leader: str = "", week_offset: int = 0):
    today = date.today()
    monday = today - timedelta(days=today.weekday()) + timedelta(weeks=week_offset)
    week_start = monday.isoformat()
    week_end   = (monday + timedelta(6)).isoformat()

    # Load all meetings from persistent store
    all_meetings = []
    tbd_meetings = []
    vacations = []
    raw = load_data()
    for m in raw.get("meetings", []):
        # 休假单独提取
        if "休假" in m.get("title", "") or "休假" in m.get("description", ""):
            vacations.append(m)
            continue
        md = m.get("date", "")
        if not md or m.get("status") == "tbd":
            tbd_meetings.append(m)
        elif md in (week_start, week_end) or (md >= week_start and md <= week_end):
            all_meetings.append(m)

    days = {}
    for i in range(7):
        d = monday + timedelta(days=i)
        days[d.isoformat()] = []

    leaders_set = set()
    for m in all_meetings:
        m_date = m.get("date","")
        if m_date in days:
            m2 = dict(m)
            m2["status"] = meeting_status(m)
            m2["color"] = get_leader_color(m.get("primary_leader",""))[0]
            days[m_date].append(m2)
            for a in m.get("attendees",[]):
                leaders_set.add(a)

    for day in days:
        days[day].sort(key=lambda x: x.get("time") or "00:00")

    # apply leader filter: primary_leader 或 attendees 任一匹配即显示
    if filter_leader:
        for day in days:
            days[day] = [m for m in days[day]
                         if m.get("primary_leader") == filter_leader
                         or any(filter_leader in a for a in m.get("attendees",[]))]
        tbd_meetings = [m for m in tbd_meetings
                        if m.get("primary_leader") == filter_leader
                        or any(filter_leader in a for a in m.get("attendees",[]))]

    return {
        "week_start": week_start,
        "week_end":   week_end,
        "today": today_info(),
        "days": days,
        "tbd": tbd_meetings,
        "vacations": vacations,
        "all_leaders": sorted(leaders_set),
    }

@app.get("/api/meetings")
def api_meetings():
    return load_data().get("meetings",[])

@app.post("/api/meetings")
def api_add(meeting: dict):
    data = load_data()
    if meeting.get("id") is None:
        meeting["id"] = str(uuid.uuid4())[:8]
    meeting = {k: v for k, v in meeting.items() if v is not None}
    # 自动归档领导名称
    meeting = normalize_meeting_leaders(meeting)
    data["meetings"].append(meeting)
    save_data(data)
    broadcast({"type": "meeting_added", "meeting": meeting})
    return meeting

@app.put("/api/meetings/{meeting_id}")
def api_update(meeting_id: str, updates: dict):
    data = load_data()
    for i, m in enumerate(data["meetings"]):
        if str(m.get("id")) == meeting_id:
            # 自动归档领导名称
            updates = normalize_meeting_leaders(updates)
            data["meetings"][i] = {**m, **updates, "id": m.get("id")}
            save_data(data)
            broadcast({"type": "meeting_updated", "meeting": data["meetings"][i]})
            return data["meetings"][i]
    raise HTTPException(404, "会议未找到")

@app.delete("/api/meetings/{meeting_id}")
def api_delete(meeting_id: str):
    data = load_data()
    n = len(data["meetings"])
    data["meetings"] = [m for m in data["meetings"] if str(m.get("id")) != meeting_id]
    if len(data["meetings"]) == n:
        raise HTTPException(404, "未找到")
    save_data(data)
    broadcast({"type": "meeting_deleted", "meeting_id": meeting_id})
    return {"ok": True}

# ── 出差管理 API ────────────────────────────────────────────
@app.get("/api/travels")
def api_travels():
    """获取所有出差记录"""
    return load_travel_data().get("travels", [])

@app.get("/api/travels/active")
def api_active_travels():
    """获取当前正在进行的出差(根据你提供的信息自动判定)"""
    today = date.today().isoformat()
    travels = load_travel_data().get("travels", [])
    active = []
    for t in travels:
        start = t.get("start_date", "")
        end = t.get("end_date", "")
        # 判定逻辑:今天是否在出差时间范围内
        if start <= today <= end:
            active.append(t)
    return active

@app.get("/api/travels/leader/{leader_name}")
def api_leader_travels(leader_name: str):
    """获取指定领导的出差记录"""
    travels = load_travel_data().get("travels", [])
    # 归一化领导名称
    normalized = normalize_leader_name(leader_name)
    return [t for t in travels if normalize_leader_name(t.get("leader", "")) == normalized]

@app.post("/api/travels")
def api_add_travel(travel: dict):
    """添加出差记录"""
    data = load_travel_data()
    if travel.get("id") is None:
        travel["id"] = str(uuid.uuid4())[:8]
    # 归一化领导名称
    if travel.get("leader"):
        travel["leader"] = normalize_leader_name(travel["leader"])
    data["travels"].append(travel)
    save_travel_data(data)
    broadcast_travel({"type": "travel_added", "travel": travel})
    return travel

@app.put("/api/travels/{travel_id}")
def api_update_travel(travel_id: str, updates: dict):
    """更新出差记录"""
    data = load_travel_data()
    for i, t in enumerate(data["travels"]):
        if str(t.get("id")) == travel_id:
            if updates.get("leader"):
                updates["leader"] = normalize_leader_name(updates["leader"])
            data["travels"][i] = {**t, **updates, "id": t.get("id")}
            save_travel_data(data)
            broadcast_travel({"type": "travel_updated", "travel": data["travels"][i]})
            return data["travels"][i]
    raise HTTPException(404, "出差记录未找到")

@app.delete("/api/travels/{travel_id}")
def api_delete_travel(travel_id: str):
    """删除出差记录"""
    data = load_travel_data()
    n = len(data["travels"])
    data["travels"] = [t for t in data["travels"] if str(t.get("id")) != travel_id]
    if len(data["travels"]) == n:
        raise HTTPException(404, "未找到")
    save_travel_data(data)
    broadcast_travel({"type": "travel_deleted", "travel_id": travel_id})
    return {"ok": True}

# ── 初始化全部会议数据 ────────────────────────────────────────
def get_week27_dates():
    """本周一~周日日期"""
    today_d = date.today()
    monday = today_d - timedelta(days=today_d.weekday())
    return {i: (monday + timedelta(days=i)).isoformat() for i in range(7)}

def bootstrap():
    if DATA_FILE.exists():
        # 已有数据,跳过
        return
    d = get_week27_dates()

    def D(offset: int, day_cn: str) -> str:
        return d[offset]

    base = [
        # ── 周一 06-29 ──────────────────────────────────────
        {"date":D(0,"周一"),"day":"周一","time":"08:30","duration":30,
         "title":"数科碰头会","location":"C309",
         "attendees":["孟庆军"],"primary_leader":"孟庆军",
         "description":"数科碰头会","status":"pending"},
        {"date":D(0,"周一"),"day":"周一","time":"09:00","duration":90,
         "title":"数科业务周会","location":"C309",
         "attendees":["孟庆军","武方杰"],"primary_leader":"孟庆军",
         "description":"数科业务周会","status":"pending"},
        {"date":D(0,"周一"),"day":"周一","time":"10:30","duration":90,
         "title":"数科专题党委(全面从严治党)","location":"C309",
         "attendees":["孟庆军"],"primary_leader":"孟庆军",
         "description":"数科专题党委(全面从严治党)","status":"pending"},
        {"date":D(0,"周一"),"day":"周一","time":"13:45","duration":195,
         "title":"数科党委","location":"C309",
         "attendees":["孟庆军"],"primary_leader":"孟庆军",
         "description":"数科党委","status":"pending"},
        {"date":D(0,"周一"),"day":"周一","time":"14:30","duration":120,
         "title":"质保体系有效性-集团良好实践落实方案评审","location":"C305",
         "attendees":["武方杰"],"primary_leader":"武方杰",
         "description":"质保体系有效性-集团良好实践落实方案评审","status":"pending"},

        # ── 周二 06-30 ──────────────────────────────────────
        {"date":D(1,"周二"),"day":"周二","time":"08:30","duration":30,
         "title":"现场软件升级方案评审","location":"C305",
         "attendees":["武方杰"],"primary_leader":"武方杰",
         "description":"现场软件升级方案评审","status":"pending"},
        {"date":D(1,"周二"),"day":"周二","time":"08:45","duration":105,
         "title":"广利核深化改革会议","location":"C309",
         "attendees":["孟庆军","陈广","吴显东"],"primary_leader":"孟庆军",
         "description":"广利核深化改革会议","status":"pending"},
        {"date":D(1,"周二"),"day":"周二","time":"09:00","duration":60,
         "title":"安委会办公室专题会","location":"C401",
         "attendees":["武方杰"],"primary_leader":"武方杰",
         "description":"安委会办公室专题会","status":"pending"},
        {"date":D(1,"周二"),"day":"周二","time":"10:30","duration":90,
         "title":"阿里现场检查发现的问题处理进展专题汇报会","location":"C309",
         "attendees":["孟庆军"],"primary_leader":"孟庆军",
         "description":"阿里现场检查发现的问题处理进展专题汇报会","status":"pending"},
        {"date":D(1,"周二"),"day":"周二","time":"13:30","duration":150,
         "title":"党委中心组学习","location":"A301",
         "attendees":["武方杰","孟庆军","陈广","裴红伟","施波"],"primary_leader":"武方杰",
         "description":"广利核党委理论中心组学习(总经理部成员)","status":"pending"},
        {"date":D(1,"周二"),"day":"周二","time":"16:00","duration":90,
         "title":"双50攻坚会","location":"C309",
         "attendees":["武方杰","孟庆军","陈广","裴红伟","施波"],"primary_leader":"总经理部",
         "description":"双50党委/攻坚会","status":"pending"},
        {"date":D(1,"周二"),"day":"周二","time":"18:00","duration":60,
         "title":"HPC-UDG项目法国联营端子排接线顺序问题","location":"C309",
         "attendees":["孟庆军"],"primary_leader":"孟庆军",
         "description":"HPC-UDG项目法国联营发现的端子排接线顺序问题","status":"pending"},

        # ── 周三 07-01 ──────────────────────────────────────
        {"date":D(2,"周三"),"day":"周三","time":"09:00","duration":150,
         "title":"工程建设统筹推进小组集团内部首次会议","location":"C401",
         "attendees":["孟庆军"],"primary_leader":"孟庆军",
         "description":"工程建设统筹推进小组集团内部首次会议","status":"pending"},
        {"date":D(2,"周三"),"day":"周三","time":"09:00","duration":30,
         "title":"现场软件升级方案评审(补)","location":"C305",
         "attendees":["武方杰"],"primary_leader":"武方杰",
         "description":"现场软件升级方案评审(补)","status":"pending"},
        {"date":D(2,"周三"),"day":"周三","time":"11:30","duration":45,
         "title":"4号楼装修监理讨论","location":"孟总办公室",
         "attendees":["武方杰"],"primary_leader":"武方杰",
         "description":"4号楼装修监理讨论","status":"pending"},
        {"date":D(2,"周三"),"day":"周三","time":"14:00","duration":60,
         "title":"经验反馈专业会运作","location":"C305",
         "attendees":["武方杰"],"primary_leader":"武方杰",
         "description":"经验反馈专业会运作","status":"pending"},
        {"date":D(2,"周三"),"day":"周三","time":"16:00","duration":90,
         "title":"双50攻坚会(续/补)","location":"C309",
         "attendees":["武方杰","陈广","裴红伟","施波"],"primary_leader":"总经理部",
         "description":"双50攻坚会","status":"pending"},

        # ── 周四 07-02 ──────────────────────────────────────
        {"date":D(3,"周四"),"day":"周四","time":"09:00","duration":60,
         "title":"召回讨论","location":"C305",
         "attendees":["武方杰"],"primary_leader":"武方杰",
         "description":"召回讨论","status":"pending"},

        # ── 周五 07-03 ──────────────────────────────────────
        {"date":D(4,"周五"),"day":"周五","time":"09:00","duration":60,
         "title":"和睦天工测试分工建议专题汇报","location":"北京C401",
         "attendees":["孟庆军"],"primary_leader":"孟庆军",
         "description":"和睦天工测试分工建议专题汇报","status":"pending"},
        {"date":D(4,"周五"),"day":"周五","time":"09:00","duration":60,
         "title":"适航工作方法建议专题汇报","location":"北京C401",
         "attendees":["孟庆军"],"primary_leader":"孟庆军",
         "description":"适航工作方法建议专题汇报","status":"pending"},
        {"date":D(4,"周五"),"day":"周五","time":"09:00","duration":90,
         "title":"广上分双周会","location":"北京",
         "attendees":["沈玉文"],"primary_leader":"沈玉文",
         "description":"广上分双周会","status":"pending"},
        {"date":D(4,"周五"),"day":"周五","time":"09:00","duration":120,
         "title":"ERP重大问题第二次月会","location":"C308",
         "attendees":["张春雷"],"primary_leader":"张春雷",
         "description":"ERP重大问题第二次月会","status":"pending"},
        {"date":D(4,"周五"),"day":"周五","time":"09:00","duration":60,
         "title":"经验反馈PG组周会","location":"A401",
         "attendees":["武方杰"],"organizer":"纪婉月","primary_leader":"武方杰",
         "description":"每周五 09:00-10:00","status":"pending","recurring":True},
        {"date":D(4,"周五"),"day":"周五","time":"10:00","duration":90,
         "title":"项目管理部项目管理室主任竞聘会","location":"北京C401",
         "attendees":["孟庆军","裴红伟"],"primary_leader":"孟庆军",
         "description":"项目管理部项目管理室主任竞聘会","status":"pending"},
        {"date":D(4,"周五"),"day":"周五","time":"10:30","duration":60,
         "title":"PCG周会","location":"A401",
         "attendees":["武方杰"],"primary_leader":"武方杰",
         "description":"PCG周会","status":"pending"},
        {"date":D(4,"周五"),"day":"周五","time":"14:00","duration":120,
         "title":"工程公司交流","location":"A301",
         "attendees":["武方杰"],"primary_leader":"武方杰",
         "description":"工程公司交流","status":"pending"},
        {"date":D(4,"周五"),"day":"周五","time":"14:00","duration":180,
         "title":"广利核巡察专题民主生活会","location":"北京C309",
         "attendees":["广利核党委委员"],"primary_leader":"广利核党委委员",
         "description":"广利核巡察专题民主生活会","status":"pending"},

        # ── 下周(7月6日 周一)─────────────────
        {"date":"2026-07-06","day":"周一","time":"13:30","duration":110,
         "title":"广利核民主生活会&政绩观专题会","location":"北京C309",
         "attendees":[],"primary_leader":"",
         "description":"","status":"pending"},
        {"date":"2026-07-06","day":"周一","time":"15:20","duration":25,
         "title":"广利核碰头会","location":"北京C309",
         "attendees":[],"primary_leader":"",
         "description":"","status":"pending"},
        {"date":"2026-07-06","day":"周一","time":"15:45","duration":105,
         "title":"广利核双周会","location":"北京C309",
         "attendees":[],"primary_leader":"",
         "description":"","status":"pending"},
        {"date":"2026-07-06","day":"周一","time":"16:00","duration":90,
         "title":"ERP-1专题会","location":"北京C308",
         "attendees":[],"primary_leader":"",
         "description":"","status":"pending"},

        # ── 待定(不分配具体日期,但显示在看板) ───────────────
        {"date":"","day":"待定","time":"","duration":0,
         "title":"上海分公司2026年第25次业务周会","location":"待定",
         "attendees":["陈广"],"primary_leader":"陈广",
         "description":"上海分公司业务周会","status":"tbd"},
        {"date":"","day":"待定","time":"","duration":0,
         "title":"广利核深化改革","location":"待定",
         "attendees":["陈广","裴红伟"],"primary_leader":"裴红伟",
         "description":"公司级改革会议","status":"tbd"},
        {"date":"","day":"待定","time":"","duration":0,
         "title":"广利核专题党委会","location":"待定",
         "attendees":["陈广","裴红伟"],"primary_leader":"裴红伟",
         "description":"党委专题会议","status":"tbd"},
        {"date":"","day":"待定","time":"","duration":0,
         "title":"采购上海分公司人力会","location":"待定",
         "attendees":["裴红伟"],"primary_leader":"裴红伟",
         "description":"采购上海分公司人力会(参会人:学财经理、王志嘉、张磊)","status":"tbd"},
        {"date":"","day":"待定","time":"","duration":0,
         "title":"多项目算法排查专项会","location":"待定",
         "attendees":["裴红伟"],"primary_leader":"裴红伟",
         "description":"多项目算法排查专项会(参会人:尹志伟)","status":"tbd"},
        {"date":"","day":"待定","time":"","duration":0,
         "title":"太平岭5、6上线管理双周会","location":"待定",
         "attendees":["裴红伟"],"primary_leader":"裴红伟",
         "description":"太平岭5、6上线管理双周会","status":"tbd"},
    ]

    meetings = [{"id": str(uuid.uuid4())[:8], **m} for m in base]
    save_data({"meetings": meetings, "version": 1})

    today_d = date.today()
    monday = today_d - timedelta(days=today_d.weekday())
    sunday = monday + timedelta(days=6)
    print(f"✅ 初始化 {len(meetings)} 条会议(第27周 {monday.isoformat()} ~ {sunday.isoformat()})")

bootstrap()

# ── 前端 HTML ───────────────────────────────────────────────
HTML = r"""

<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>广利核日程看板</title>
<style>
:root {
  --bg: #f0f2f5;
  --card: #ffffff;
  --past: #bdbdbd;
  --now:  #00c853;
  --upcoming: #1565c0;
  --tbd:  #ff6d00;
  --border: #e8e8e8;
  --text: #202124;
  --text2: #5f6368;
  --radius: 10px;
  --shadow: 0 1px 4px rgba(0,0,0,0.07);
  --shadow-md: 0 4px 16px rgba(0,0,0,0.1);
  --shadow-lg: 0 8px 32px rgba(0,0,0,0.14);

  /* 领导色 */
  --武方杰总: #667eea;
  --裴红伟总: #e91e63;
  --陈广总:   #00c853;
  --施波总:   #43a047;
  --孟庆军总: #ff9800;
  --吴显东总: #9c27b0;
  --总经理部: #37474f;
}
* { margin:0; padding:0; box-sizing:border-box; }
body { font-family: -apple-system,"PingFang SC","Microsoft YaHei",Arial,sans-serif;
       background: var(--bg); color: var(--text); min-height:100vh; font-size:14px; }

/* ── 顶栏 ── */
header { background: linear-gradient(135deg,#1a237e 0%,#283593 60%,#3949ab 100%);
         color: white; padding: 10px 20px; display:flex; align-items:center;
         justify-content:space-between; flex-wrap:wrap; gap:8px; position:sticky; top:0; z-index:100; box-shadow: var(--shadow-md); }
header .title-group { display:flex; align-items:center; justify-content:center; gap:12px; flex:1; }
header .title-group h1 { font-size:18px; font-weight:600; letter-spacing:0.5px; }
header .subtitle { font-size:11px; opacity:0.8; }
.live-badge { background:rgba(255,255,255,0.15); border:1px solid rgba(255,255,255,0.25);
              border-radius:20px; padding:4px 12px; font-size:12px; display:flex; align-items:center; gap:6px; }
.status-dot { width:7px; height:7px; border-radius:50%; background:#69f0ae;
              animation:pulse 2s infinite; }
@keyframes pulse { 0%,100%{opacity:1} 50%{opacity:0.3} }

/* ── 筛选栏 ── */
.filter-bar { background: white; border-bottom: 1px solid var(--border);
              padding: 10px 24px; display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
.filter-label { font-size:12px; color:var(--text2); font-weight:500; margin-right:4px; }
.filter-chip { border:1.5px solid var(--border); border-radius:20px; padding:3px 12px;
                font-size:12px; cursor:pointer; transition:all 0.15s; background:white;
                color:var(--text2); white-space:nowrap; }
.filter-chip:hover { border-color:#667eea; color:#667eea; }
.filter-chip.active { background:#667eea; border-color:#667eea; color:white; }
.filter-chip .dot { display:inline-block; width:8px; height:8px; border-radius:50%;
                    margin-right:5px; vertical-align:middle; }

/* ── 主体布局 ── */
.main { max-width:1400px; margin:0 auto; padding:16px; display:grid;
        grid-template-columns:1fr 380px; gap:16px; align-items:start; }
@media(max-width:960px){ .main{grid-template-columns:1fr} }

/* 右侧列:出差面板 + 周视图 */
.main > div:last-child { display:flex; flex-direction:column; gap:12px; }

/* ── 今日概览 ── */
.today-panel { background:var(--card); border-radius:var(--radius);
               box-shadow:var(--shadow); overflow:hidden; }
.today-header { padding:12px 14px 10px; border-bottom:1px solid var(--border);
                display:flex; justify-content:space-between; align-items:flex-start; }
.today-date { font-size:11px; color:var(--text2); }
.today-day { font-size:22px; font-weight:700; line-height:1.1; }
.today-count { font-size:11px; color:var(--text2); margin-top:2px; }
.now-badge { background:#e8f5e9; color:#2e7d32; border-radius:5px;
             padding:2px 8px; font-size:11px; font-weight:600; white-space:nowrap; }
.now-badge.none { background:#f5f5f5; color:#9e9e9e; }

.countdown-hero {
  background: linear-gradient(135deg,#1a237e 0%,#4527a0 100%);
  color:white; border-radius:var(--radius); padding:8px 20px;
  margin-bottom:8px; box-shadow:var(--shadow-md); display:none;
}
.countdown-hero.show { display:flex; align-items:center; justify-content:center; gap:32px; }
.countdown-hero-left { display:flex; align-items:center; gap:12px; flex-shrink:0; }
.countdown-hero-center { flex-shrink:0; }
.countdown-hero-right { display:flex; align-items:center; gap:8px; flex-shrink:0; }
.countdown-hero-title { font-size:16px; font-weight:600; white-space:nowrap; }
.countdown-hero-start { font-size:12px; opacity:0.85; font-weight:500; display:flex; align-items:center; gap:4px; }
.countdown-hero-start::before { content:"⏰"; font-size:11px; }
.countdown-hero-loc { font-size:12px; opacity:0.8; display:flex; align-items:center; gap:3px; }
.countdown-hero-loc::before { content:"📍"; font-size:10px; }
.countdown-timer { display:flex; gap:4px; }
.timer-block { text-align:center; background:rgba(255,255,255,0.15); border-radius:5px;
               padding:4px 8px; min-width:38px; }
.timer-num { font-size:22px; font-weight:700; line-height:1; font-variant-numeric:tabular-nums; }
.timer-unit { font-size:9px; opacity:0.7; margin-top:1px; }
.countdown-hero.soon  { background: linear-gradient(135deg,#ff6f00 0%,#e65100 100%); }
.countdown-hero.active{ background: linear-gradient(135deg,#00c853 0%,#2e7d32 100%); }

.card-countdown { font-size:11px; margin-top:3px; display:flex; align-items:center; gap:4px; }
.cd-time { font-family:"SF Mono","Consolas",monospace; font-weight:600;
           font-variant-numeric:tabular-nums; color:var(--text);
           background:#f0f0f0; padding:0px 4px; border-radius:3px; font-size:11px; }
.cd-time.urgent  { background:#fff3e0; color:#e65100; }
.cd-time.active  { background:#e8f5e9; color:#2e7d32; }

.today-meetings { padding:8px; display:flex; flex-direction:column; gap:4px; max-height:calc(100vh - 200px); overflow-y:auto; }

.meeting-card { border-radius:6px; padding:6px 12px; background:#fafbfc;
                border-left:3px solid var(--upcoming); transition:all 0.2s; cursor:pointer; }
.meeting-card:hover { box-shadow:var(--shadow-md); transform:translateY(-1px); }
.meeting-card.now  { border-left-color:var(--now); background:#fafffe; animation:blinkPulse 2s ease-in-out infinite; }
@keyframes blinkPulse { 0%, 100% { background:#fafffe; box-shadow:0 0 0 0 rgba(76,175,80,0); } 50% { background:#e8f5e9; box-shadow:0 0 8px 2px rgba(76,175,80,0.3); } }
@keyframes blinkPulseMini { 0%, 100% { background:#fafffe; } 50% { background:#e8f5e9; } }
.meeting-card.past { border-left-color:var(--past); background:#fafafa; opacity:0.7; }
.meeting-card.tbd  { border-left-color:var(--tbd); background:#fffbf0; }

.meeting-card-main { display:flex; align-items:center; gap:12px; }
.card-time-col { flex-shrink:0; text-align:left; min-width:70px; }
.card-time { font-size:18px; font-weight:700; color:var(--text); font-variant-numeric:tabular-nums; }
.card-duration { font-size:9px; color:var(--text2); margin-top:1px; }
.card-title-col { flex:1; min-width:0; display:flex; align-items:center; justify-content:center; padding:0 20px; }
.card-title { font-size:13px; font-weight:600; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.card-meta-col { flex-shrink:0; display:flex; align-items:center; gap:8px; margin-left:auto; margin-right:16px; }
.card-badge { font-size:10px; padding:1px 6px; border-radius:8px; font-weight:500; white-space:nowrap; }
.card-badge.now    { background:#e8f5e9; color:#2e7d32; }
.card-badge.upcoming { background:#e3f2fd; color:#1565c0; }
.card-badge.past   { background:#f5f5f5; color:#9e9e9e; }
.card-badge.tbd    { background:#fff3e0; color:#e65100; }
.card-leader { font-size:11px; color:var(--text2); display:inline-flex; align-items:center; gap:3px; margin-right:8px; }
.card-leaders { display:flex; flex-direction:column; flex-wrap:nowrap; gap:2px; }
.card-location-col { flex-shrink:0; text-align:right; min-width:80px; }
.card-location { font-size:14px; color:var(--text); font-weight:600; }
.card-actions { display:flex; gap:4px; margin-top:6px; padding-top:6px; border-top:1px solid var(--border); }
.no-meeting-msg { text-align:center; color:var(--text2); font-size:12px; padding:16px 0; font-style:italic; }

/* ── 按钮 ── */
.btn { border:none; border-radius:5px; padding:3px 8px; font-size:11px;
       cursor:pointer; transition:all 0.15s; font-family:inherit; }
.btn-edit { background:#e3f2fd; color:#1565c0; }
.btn-edit:hover { background:#bbdefb; }
.btn-del  { background:#fce4ec; color:#c62828; }
.btn-del:hover  { background:#ffcdd2; }
.btn-add  { display:block; width:calc(100% - 16px); margin:8px; padding:8px;
            background:#667eea; color:white; border-radius:6px; border:none;
            font-size:13px; cursor:pointer; text-align:center; }
.btn-add:hover { background:#5568d3; }

/* ── 周视图侧栏 ── */
.week-panel { display:flex; flex-direction:column; gap:12px; width:100%; }
.week-nav { display:flex; align-items:center; justify-content:center; gap:12px;
             padding:10px 0 6px; }
.week-nav-btn { background:#f0f2f5; border:1px solid #ddd; border-radius:6px;
                padding:5px 14px; cursor:pointer; font-size:14px; color:#333;
                transition:all .15s; display:flex; align-items:center; gap:4px; }
.week-nav-btn:hover { background:#e0e0e0; }
.week-nav-label { font-size:14px; font-weight:600; color:#333; min-width:180px; text-align:center; }
.week-today-btn { background:#e3f2fd; border:1px solid #90caf9; color:#1565c0;
                  border-radius:6px; padding:5px 14px; cursor:pointer; font-size:13px; }
.week-today-btn:hover { background:#bbdefb; }
.day-card { cursor:pointer; transition:all .15s; border-radius:6px; overflow:hidden; }
.day-card:hover { box-shadow:var(--shadow-md); transform:translateY(-1px); }
.day-card.selected { border:2px solid #1565c0; box-shadow:0 0 0 3px rgba(21,101,192,.2); }
.today-hd { background:#e3f2fd !important; color:#1565c0 !important; }
.day-card.selected .day-card-hd { background:#1565c0; color:#fff; }
.day-card.selected .day-num { background:rgba(255,255,255,.3); color:#fff; }
.day-card { background:var(--card); box-shadow:var(--shadow); }
.day-card-hd { padding:8px 10px; font-size:12px; font-weight:600;
               border-bottom:1px solid var(--border); display:flex;
               justify-content:space-between; align-items:center;
               background:#fafbfc; }
.day-card-hd .day-num { font-size:10px; color:var(--text2); font-weight:400; }
.day-card-hd.today-hd { background:linear-gradient(135deg,#e8eaf6,#e3f2fd); color:#1a237e; }
.day-card-hd.today-hd .day-num { color:#5c6bc0; }
.day-items { padding:6px 8px; }
.mini-item { padding:4px 6px; border-radius:4px; margin-bottom:3px; font-size:11px;
             border-left:2px solid var(--upcoming); background:#fafbfc; cursor:pointer; transition:all 0.15s; position:relative; }
.mini-item:hover { background:#f0f2ff; }
.mini-item.now   { border-left-color:var(--now); background:#fafffe; animation:blinkPulseMini 2s ease-in-out infinite; }
.mini-item.past  { border-left-color:var(--past); opacity:0.6; }
.mini-item.tbd   { border-left-color:var(--tbd); background:#fffbf0; }
.mini-time { font-weight:600; color:var(--text); font-size:10px; }
.mini-title { font-weight:500; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.mini-loc { color:var(--text2); font-size:10px; }
.mini-leaders { font-size:10px; margin-top:1px; }
.no-item { color:var(--text2); font-size:12px; padding:4px 0; font-style:italic; }

/* ── 待定区 ── */
.tbd-section { background:var(--card); border-radius:var(--radius); box-shadow:var(--shadow);
               padding:10px; margin-top:4px; }
.tbd-title { font-size:12px; font-weight:600; color:var(--tbd); margin-bottom:8px;
             display:flex; align-items:center; gap:4px; }
.tbd-item { padding:6px 8px; border-radius:4px; background:#fffbf0;
            border-left:2px solid var(--tbd); margin-bottom:4px; font-size:11px; cursor:pointer; transition:all 0.15s; }
.tbd-item:hover { background:#fff3e0; transform:translateX(2px); }
.tbd-item-title { font-weight:600; margin-bottom:2px; }
.tbd-item-att { color:var(--text2); font-size:10px; }

/* ── 弹窗 ── */
.modal-overlay { position:fixed; inset:0; background:rgba(0,0,0,0.5);
                 display:flex; align-items:center; justify-content:center;
                 z-index:1000; padding:16px; }
.modal { background:white; border-radius:12px; padding:24px; width:100%;
         max-width:460px; box-shadow:var(--shadow-lg); max-height:90vh; overflow-y:auto; }
.modal h2 { font-size:17px; margin-bottom:16px; font-weight:700; }
.form-group { margin-bottom:12px; }
.form-group label { display:block; font-size:12px; color:var(--text2); margin-bottom:4px; font-weight:500; }
.form-group input, .form-group select, .form-group textarea {
  width:100%; padding:8px 12px; border:1.5px solid var(--border); border-radius:6px;
  font-size:14px; font-family:inherit; outline:none; transition:border 0.2s; }
.form-group input:focus, .form-group select:focus { border-color:#667eea; }
.form-row { display:grid; grid-template-columns:1fr 1fr; gap:10px; }
.modal-actions { display:flex; gap:8px; margin-top:18px; justify-content:flex-end; }
.btn-save { background:#667eea; color:white; }
.btn-cancel { background:#f5f5f5; color:var(--text); }
.hidden { display:none !important; }

/* ── Toast ── */
.toast { position:fixed; bottom:24px; right:24px; background:#323232; color:white;
         padding:10px 16px; border-radius:8px; font-size:13px; z-index:500;
         transition:opacity 0.3s; }
.toast.success { background:#2e7d32; }
.toast.error   { background:#c62828; }
.toast.show    { opacity:1; }
.toast.hide    { opacity:0; pointer-events:none; }

/* ── 滚动条 ── */
.today-meetings::-webkit-scrollbar { width:4px; }
.today-meetings::-webkit-scrollbar-thumb { background:#ddd; border-radius:2px; }

/* ── 出差统计面板 ── */
.travel-panel { background:var(--card); border-radius:var(--radius); box-shadow:var(--shadow);
                padding:12px; width:100%; box-sizing:border-box; }
.travel-panel-header { display:flex; align-items:center; justify-content:space-between;
                       margin-bottom:10px; padding-bottom:8px; border-bottom:1px solid var(--border); }
.travel-panel-title { font-size:14px; font-weight:600; color:var(--text);
                      display:flex; align-items:center; gap:6px; }
.travel-count { background:#e3f2fd; color:#1565c0; padding:2px 8px; border-radius:10px;
                font-size:11px; font-weight:600; }
.travel-list { display:flex; flex-direction:column; gap:8px; }
.travel-item { display:flex; align-items:center; gap:12px; padding:10px 12px;
               background:#fafbfc; border-radius:6px; border-left:3px solid #667eea;
               transition:all 0.15s; }
.travel-item:hover { background:#f0f2ff; transform:translateX(2px); }
.travel-item.active { border-left-color:#00c853; background:#f0fff4; }
.travel-item.upcoming { border-left-color:#ff9800; background:#fff8e1; }
.travel-item.past { border-left-color:#9e9e9e; background:#f5f5f5; opacity:0.7; }
.travel-leader { min-width:70px; font-size:12px; font-weight:600; }
.travel-info { flex:1; }
.travel-dest { font-size:13px; font-weight:600; color:var(--text); margin-bottom:2px; }
.travel-date { font-size:11px; color:var(--text2); }
.travel-flight { font-size:11px; color:#667eea; background:#e8eaf6; padding:2px 6px;
                 border-radius:4px; font-family:"SF Mono","Consolas",monospace; }
.travel-status { font-size:10px; padding:2px 6px; border-radius:4px; font-weight:500; }
.travel-status.active { background:#e8f5e9; color:#2e7d32; }
.travel-status.upcoming { background:#fff3e0; color:#e65100; }
.travel-status.past { background:#f5f5f5; color:#757575; }
.travel-empty { text-align:center; color:var(--text2); font-size:12px; padding:16px 0;
                font-style:italic; }
</style>
</head>
<body>

<header>
  <a href="/" class="back-home-btn" style="font-size:14px;color:rgba(255,255,255,0.8);text-decoration:none;margin-right:12px;transition:color 0.2s;" onmouseover="this.style.color='#fff'" onmouseout="this.style.color='rgba(255,255,255,0.8)'">🏠 返回首页</a>
  <div class="title-group">
    <h1>📅 广利核日程看板</h1>
    <div class="subtitle" id="subtitle">加载中...</div>
  </div>
  <div class="live-badge">
    <span class="status-dot"></span>实时同步
  </div>
</header>

<div class="filter-bar" id="filterBar">
  <span class="filter-label">筛选:</span>
  <!-- 动态生成 -->
</div>

<div class="countdown-hero" id="countdownHero">
  <div class="countdown-hero-left">
    <div class="countdown-hero-title" id="cdTitle">-</div>
    <div class="countdown-hero-start" id="cdStart">-</div>
  </div>
  <div class="countdown-hero-center">
    <div class="countdown-timer" id="cdTimer">
      <div class="timer-block"><div class="timer-num" id="cdH">-</div><div class="timer-unit">时</div></div>
      <div class="timer-block"><div class="timer-num" id="cdM">-</div><div class="timer-unit">分</div></div>
      <div class="timer-block"><div class="timer-num" id="cdS">-</div><div class="timer-unit">秒</div></div>
    </div>
  </div>
  <div class="countdown-hero-right">
    <div class="countdown-hero-loc" id="cdLoc">-</div>
  </div>
</div>

<div class="main">
  <!-- 左:今日详细 -->
  <div>
    <div class="today-panel">
      <div class="today-header">
        <div>
          <div class="today-date" id="todayDate">-</div>
          <div class="today-day" id="todayDay">-</div>
          <div class="today-count" id="todayCount">-</div>
        </div>
        <div id="nowBadge" class="now-badge none">-</div>
      </div>
      <div class="today-meetings" id="todayList"></div>
      <button class="btn-add" onclick="openModal()">+ 添加会议</button>
    </div>

    <!-- 待定区 -->
    <div class="tbd-section" id="tbdSection"></div>
  </div>

  <!-- 右:周视图 + 出差 -->
  <div>
    <!-- 出差统计面板 -->
    <div class="travel-panel" id="travelPanel">
      <div class="travel-panel-header">
        <div class="travel-panel-title">✈️ 领导出差</div>
        <div style="display:flex;align-items:center;gap:8px;">
          <span class="travel-count" id="travelCount">0 人出差中</span>
          <button class="btn" style="padding:3px 10px;font-size:11px;" onclick="openTravelModal()">+ 添加</button>
        </div>
      </div>
      <div class="travel-list" id="travelList">
        <div class="travel-empty">暂无出差信息</div>
      </div>
    </div>

    <div class="week-panel">
      <div class="week-nav">
        <button class="week-nav-btn" onclick="navigateWeek(-1)"><span>◀</span><span>上一周</span></button>
        <span class="week-nav-label" id="weekNavLabel">-</span>
        <button class="week-nav-btn" onclick="navigateWeek(1)"><span>下一周</span><span>▶</span></button>
        <button class="week-today-btn" onclick="goToToday()">↺ 本周</button>
      </div>
      <div id="weekPanel"></div>
    </div>
  </div>
</div>

<!-- 弹窗 -->
<div class="modal-overlay hidden" id="modalOverlay" onclick="if(event.target===this)closeModal()">
  <div class="modal">
    <h2 id="modalTitle">添加会议</h2>
    <div class="form-group"><label>会议名称 *</label>
      <input id="fTitle" placeholder="例如:项目评审会"></div>
    <div class="form-row">
      <div class="form-group"><label>日期</label><input type="date" id="fDate"></div>
      <div class="form-group"><label>开始时间</label><input type="time" id="fTime" value="09:00"></div>
    </div>
    <div class="form-row">
      <div class="form-group"><label>时长(分钟)</label><input type="number" id="fDuration" value="60" min="15" max="480"></div>
      <div class="form-group"><label>地点</label><input id="fLocation" placeholder="C305"></div>
    </div>
    <div class="form-group"><label>主要负责人</label>
      <select id="fPrimary">
        <option value="孟庆军">孟庆军</option>
        <option value="张春雷">张春雷</option>
        <option value="施波">施波</option>
        <option value="李明钢">李明钢</option>
        <option value="裴红伟">裴红伟</option>
        <option value="陈广">陈广</option>
        <option value="吴显东">吴显东</option>
        <option value="沈玉文">沈玉文</option>
        <option value="武方杰">武方杰</option>
        <option value="总经理部">总经理部</option>
      </select>
    </div>
    <div class="form-group"><label>所有参与者(空格分隔)</label>
      <input id="fAttendees" placeholder="武方杰总 裴红伟总"></div>
    <div class="form-group"><label>备注</label>
      <textarea id="fDescription" rows="2" placeholder="可选备注"></textarea>
    </div>
    <div class="modal-actions">
      <button class="btn btn-cancel" onclick="closeModal()">取消</button>
      <button class="btn btn-save" onclick="saveMeeting()">保存</button>
      <button class="btn btn-del hidden" id="modalDeleteBtn" onclick="deleteMeetingFromModal()">🗑️ 删除</button>
    </div>
  </div>
</div>

<!-- 出差管理弹窗 -->
<div class="modal-overlay hidden" id="travelModalOverlay" onclick="if(event.target===this)closeTravelModal()">
  <div class="modal">
    <h2 id="travelModalTitle">添加出差</h2>
    <div class="form-group"><label>领导姓名 *</label>
      <select id="tLeader">
        <option value="孟庆军">孟庆军</option>
        <option value="张春雷">张春雷</option>
        <option value="施波">施波</option>
        <option value="李明钢">李明钢</option>
        <option value="裴红伟">裴红伟</option>
        <option value="陈广">陈广</option>
        <option value="吴显东">吴显东</option>
        <option value="沈玉文">沈玉文</option>
        <option value="武方杰">武方杰</option>
      </select>
    </div>
    <div class="form-row">
      <div class="form-group"><label>开始日期 *</label><input type="date" id="tStartDate"></div>
      <div class="form-group"><label>结束日期 *</label><input type="date" id="tEndDate"></div>
    </div>
    <div class="form-group"><label>出差地点 *</label>
      <input id="tDestination" placeholder="例如:上海、深圳"></div>
    <div class="form-group"><label>航班号(可选)</label>
      <input id="tFlight" placeholder="例如:CA1234、MU5678"></div>
    <div class="form-group"><label>备注</label>
      <textarea id="tNote" rows="2" placeholder="可选备注"></textarea>
    </div>
    <div class="modal-actions">
      <button class="btn btn-cancel" onclick="closeTravelModal()">取消</button>
      <button class="btn btn-save" onclick="saveTravel()">保存</button>
    </div>
  </div>
</div>

<div class="toast hide" id="toast"></div>

<script>
// ── 全局 ──────────────────────────────────────────────────
let scheduleData  = null;
let currentFilter  = "";
let editingId      = null;
let eventSrc       = null;
const dayNames     = ['周日','周一','周二','周三','周四','周五','周六'];
const LEADER_COLOR = {
  '孟庆军': '#ff9800','张春雷': '#e91e63','施波':  '#43a047',
  '李明钢': '#0288d1','裴红伟': '#e91e63','陈广':   '#00c853',
  '吴显东': '#9c27b0','沈玉文': '#3f51b5','武方杰': '#667eea',
  '总经理部':'#37474f',
};

let travelData = [];  // 出差数据

async function init() {
  await Promise.all([loadData(), loadTravelData()]);
  connectSSE();
  setInterval(updateClock, 1000);
  // 自动滚动会在 renderToday() 中自动检测并启动
}
async function loadData() {
  try {
    const url = currentFilter
      ? `/api/schedule?filter_leader=${encodeURIComponent(currentFilter)}&week_offset=${weekOffset}`
      : `/api/schedule?week_offset=${weekOffset}`;
    scheduleData = await (await fetch(url)).json();
    renderAll();
    startCountdown();
    // 数据加载完成后渲染出差面板
    if (travelData) renderTravelPanel();
  } catch(e) { showToast('加载失败','error'); }
}

// ── 出差数据 ──────────────────────────────────────────────
async function loadTravelData() {
  try {
    travelData = await (await fetch('/api/travels')).json();
    // 确保 scheduleData 已加载
    if (scheduleData && scheduleData.today) {
      renderTravelPanel();
    }
  } catch(e) { console.error('加载出差数据失败', e); }
}

// ── 出差数据 ───────────────────────────────
function renderTravelPanel() {
  const today = scheduleData?.today?.date || new Date().toISOString().slice(0, 10);
  const container = document.getElementById('travelList');
  const countEl = document.getElementById('travelCount');

  console.log('[Travel] today:', today, 'scheduleData:', scheduleData?.today, 'travelData length:', travelData?.length);

  if (!travelData || travelData.length === 0) {
    container.innerHTML = '<div class="travel-empty">暂无出差信息</div>';
    countEl.textContent = '0 人出差中';
    return;
  }

  // 按时间状态分类并排序
  const active = [];
  const upcoming = [];
  const past = [];

  for (const t of travelData) {
    const start = t.start_date || '';
    const end = t.end_date || '';
    if (start <= today && today <= end) {
      active.push(t);
    } else if (start > today) {
      upcoming.push(t);
    } else {
      past.push(t);
    }
  }

  console.log('[Travel] active:', active.length, 'upcoming:', upcoming.length, 'past:', past.length);

  // 更新计数
  countEl.textContent = `${active.length} 人出差中`;

  // 合并显示:进行中 > 即将开始 > 已结束
  const sorted = [...active, ...upcoming, ...past];

  // 本周范围:周一到周日
  const weekStart = scheduleData?.week_start || today.slice(0, 8) + '01';
  const weekEnd = scheduleData?.week_end || today;

  console.log('[Travel] weekStart:', weekStart, 'weekEnd:', weekEnd);

  // 筛选本周的出差记录(且不显示已结束)
  const thisWeekTravels = sorted.filter(t => {
    const start = t.start_date || '';
    const end = t.end_date || '';
    // 出差时间与本周有交集
    const inThisWeek = (start <= weekEnd && end >= weekStart);
    // 不显示已结束的
    const isEnded = (end < today);
    console.log('[Travel] filter:', t.leader, 'inThisWeek:', inThisWeek, 'isEnded:', isEnded, 'result:', inThisWeek && !isEnded);
    return inThisWeek && !isEnded;
  });

  console.log('[Travel] thisWeekTravels:', thisWeekTravels.length);

  if (thisWeekTravels.length === 0) {
    container.innerHTML = '<div class="travel-empty">本周无领导出差</div>';
    return;
  }

  container.innerHTML = thisWeekTravels.map(t => {
    const start = t.start_date || '';
    const end = t.end_date || '';
    let statusClass = 'past';
    let statusText = '已结束';
    if (start <= today && today <= end) {
      statusClass = 'active';
      statusText = '出差中';
    } else if (start > today) {
      statusClass = 'upcoming';
      statusText = '即将出发';
    }
    const color = LEADER_COLOR[t.leader] || '#9e9e9e';
    const flightInfo = t.flight ? `<span class="travel-flight">✈️ ${esc(t.flight)}</span>` : '';
    const days = Math.ceil((new Date(end) - new Date(start)) / (1000 * 60 * 60 * 24)) + 1;

    return `
    <div class="travel-item ${statusClass}">
      <div class="travel-leader" style="color:${color}">${esc(t.leader)}</div>
      <div class="travel-info">
        <div class="travel-dest">📍 ${esc(t.destination || '待定')}</div>
        <div class="travel-date">${start.slice(5)} ~ ${end.slice(5)} · ${days}天</div>
      </div>
      ${flightInfo}
      <span class="travel-status ${statusClass}">${statusText}</span>
    </div>`;
  }).join('');
}



// ── 出差管理 ──────────────────────────────────────────────
let editingTravelId = null;

function openTravelModal(id = null) {
  editingTravelId = id;
  document.getElementById('travelModalTitle').textContent = id ? '编辑出差' : '添加出差';
  document.getElementById('travelModalOverlay').classList.remove('hidden');
  if (id) {
    const t = travelData.find(x => x.id === id);
    if (t) {
      document.getElementById('tLeader').value = t.leader || '';
      document.getElementById('tStartDate').value = t.start_date || '';
      document.getElementById('tEndDate').value = t.end_date || '';
      document.getElementById('tDestination').value = t.destination || '';
      document.getElementById('tFlight').value = t.flight || '';
      document.getElementById('tNote').value = t.note || '';
    }
  } else {
    // 默认今天
    const today = new Date().toISOString().slice(0, 10);
    document.getElementById('tLeader').value = '武方杰总';
    document.getElementById('tStartDate').value = today;
    document.getElementById('tEndDate').value = today;
    document.getElementById('tDestination').value = '';
    document.getElementById('tFlight').value = '';
    document.getElementById('tNote').value = '';
  }
}

function closeTravelModal() {
  document.getElementById('travelModalOverlay').classList.add('hidden');
  editingTravelId = null;
}

async function saveTravel() {
  const leader = document.getElementById('tLeader').value.trim();
  const startDate = document.getElementById('tStartDate').value;
  const endDate = document.getElementById('tEndDate').value;
  const destination = document.getElementById('tDestination').value.trim();
  const flight = document.getElementById('tFlight').value.trim();
  const note = document.getElementById('tNote').value.trim();

  if (!leader || !startDate || !endDate || !destination) {
    showToast('请填写必填项', 'error');
    return;
  }
  if (startDate > endDate) {
    showToast('结束日期不能早于开始日期', 'error');
    return;
  }

  const payload = { leader, start_date: startDate, end_date: endDate, destination, flight, note };

  try {
    if (editingTravelId) {
      await fetch(`/api/travels/${editingTravelId}`, {
        method: 'PUT',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
      });
      showToast('出差信息已更新', 'success');
    } else {
      await fetch('/api/travels', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
      });
      showToast('出差信息已添加', 'success');
    }
    closeTravelModal();
    await loadTravelData();
  } catch (e) {
    showToast('保存失败', 'error');
  }
}

async function deleteTravel(id) {
  if (!confirm('确定删除这条出差记录?')) return;
  try {
    await fetch(`/api/travels/${id}`, { method: 'DELETE' });
    showToast('已删除', 'success');
    await loadTravelData();
  } catch (e) {
    showToast('删除失败', 'error');
  }
}

function connectSSE() {
  if (eventSrc) eventSrc.close();
  eventSrc = new EventSource('/api/events');
  eventSrc.onmessage = async e => {
    if (!e.data) return;
    const ev = JSON.parse(e.data);
    if (ev.type==='ping') return;
    if (ev.type && ev.type.startsWith('travel_')) {
      await loadTravelData();
    } else {
      await loadData();
    }
    const msgs = {'meeting_added':'新会议已添加','meeting_updated':'会议已更新',
                  'meeting_deleted':'会议已删除','travel_added':'出差信息已添加',
                  'travel_updated':'出差信息已更新','travel_deleted':'出差信息已删除'};
    showToast(msgs[ev.type]||'数据已更新','success');
  };
  eventSrc.onerror = () => { setTimeout(connectSSE, 3000); };
}
function updateClock() {
  const now = new Date();
  const s = now.toLocaleString('zh-CN',{hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
  if (scheduleData) {
    document.getElementById('subtitle').textContent =
      `第27周 ${scheduleData.week_start} ~ ${scheduleData.week_end}  |  ${s}`;
  }
}

// ── 渲染 ──────────────────────────────────────────────────
function renderAll() {
  updateWeekNavLabel();
  renderFilters();
  renderToday();
  renderWeek();
  renderTbd();
}
function renderFilters() {
  // 显示所有标准领导,不管是否有会议 - 顺序:孟庆军→张春雷→施波→李明钢→裴红伟→陈广→吴显东→沈玉文→武方杰
  const STANDARD_LEADERS_LIST = ['孟庆军','张春雷','施波','李明钢','裴红伟','陈广','吴显东','沈玉文','武方杰'];
  const chips = [
    `<span class="filter-chip ${!currentFilter?'active':''}" onclick="setFilter('')">全部</span>`
  ];
  for (const l of STANDARD_LEADERS_LIST) {
    const color = LEADER_COLOR[l] || '#9e9e9e';
    chips.push(
      `<span class="filter-chip ${currentFilter===l?'active':''}" onclick="setFilter('${l}')">
         <span class="dot" style="background:${color}"></span>${l}
       </span>`
    );
  }
  document.getElementById('filterBar').innerHTML =
    `<span class="filter-label">筛选:</span>` + chips.join('');
}
// ── 周导航 ──────────────────────────────────────────────
let selectedDate = null;   // 当前选中查看的日期(null=今日)
let weekOffset = 0;        // 周偏移量(0=本周)

function navigateWeek(dir) {
  weekOffset += dir;
  selectedDate = null;
  loadData();
}

function goToToday() {
  weekOffset = 0;
  selectedDate = null;
  loadData();
}

function switchToDay(date) {
  selectedDate = date;
  renderAll();
}

function updateWeekNavLabel() {
  const ws = scheduleData.week_start;
  if (!ws) return;
  const wsDate = new Date(ws + 'T12:00:00');
  wsDate.setDate(wsDate.getDate() + weekOffset * 7);
  const weDate = new Date(wsDate);
  weDate.setDate(weDate.getDate() + 6);
  const fmt = d => `${d.getMonth()+1}月${d.getDate()}日`;
  document.getElementById('weekNavLabel').textContent = `${fmt(wsDate)} - ${fmt(weDate)}`;
}

function getWeekDays() {
  const ws = scheduleData.week_start;
  if (!ws) return [];
  const wsDate = new Date(ws + 'T12:00:00');
  wsDate.setDate(wsDate.getDate() + weekOffset * 7);
  const days = [];
  for (let i = 0; i < 7; i++) {
    const d = new Date(wsDate);
    d.setDate(d.getDate() + i);
    days.push(d.toISOString().slice(0,10));
  }
  return days;
}

function getWeekMeetings() {
  const weekDays = getWeekDays();
  const result = {};
  for (const d of weekDays) {
    result[d] = scheduleData.days[d] || [];
  }
  return result;
}

function setFilter(l) {
  currentFilter = l;
  loadData();
}

function renderToday() {
  const today = scheduleData.today;
  const todayDate = selectedDate || today.date;
  const dayMap = scheduleData.days[todayDate] || [];
  const dn = new Date(todayDate + 'T12:00:00');
  const dayIdx = (dn.getDay() + 6) % 7;
  const dayNames = ['周一','周二','周三','周四','周五','周六','周日'];
  document.getElementById('todayDate').textContent = todayDate;
  document.getElementById('todayDay').textContent  = dayNames[dayIdx];
  const nowMeetings = dayMap.filter(m => m.status==='now');
  document.getElementById('todayCount').textContent = `今日 ${dayMap.length} 个会议`;
  const nb = document.getElementById('nowBadge');
  if (nowMeetings.length) {
    nb.textContent = `🔴 进行中 (${nowMeetings.length})`;
    nb.className = 'now-badge';
  } else {
    nb.textContent = '今日暂无进行中';
    nb.className = 'now-badge none';
  }
  const container = document.getElementById('todayList');
  if (!dayMap.length) {
    container.innerHTML = '<div class="no-meeting-msg">今日无安排 ✓</div>';
    stopAutoScroll();
    return;
  }
  container.innerHTML = dayMap.map(m => buildCard(m)).join('');
  // 渲染完成后检查是否需要自动滚动
  startAutoScroll();
}

function renderWeek() {
  const days = getWeekMeetings();
  const today = scheduleData.today.date;
  const sorted = Object.keys(days).sort();
  const container = document.getElementById('weekPanel');
  const sel = selectedDate || today;
  container.innerHTML = sorted.map(d => {
    const meetings = days[d] || [];
    const isToday = d === today;
    const isSelected = d === sel;
    const dn = new Date(d + 'T12:00:00');
    const dayIdx = dn.getDay();
    const dayNames = ['周日','周一','周二','周三','周四','周五','周六'];
    const label = dayNames[dayIdx];
    const dateStr = d.slice(5);
    return `
    <div class="day-card${isSelected ? ' selected' : ''}" onclick="switchToDay('${d}')">
      <div class="day-card-hd ${isToday?'today-hd':''}">
        ${label}<span class="day-num">${dateStr}</span>
      </div>
      <div class="day-items">
        ${!meetings.length ? '<div class="no-item">无安排</div>' :
          meetings.map(m => `
          <div class="mini-item ${m.status}" onclick="event.stopPropagation();openModal('${m.id}')">
            <div class="mini-time">${m.time} <span style="color:#9e9e9e;font-weight:400">${m.duration}min</span></div>
            <div class="mini-title">${esc(m.title)}</div>
            <div class="mini-leaders">${(()=>{
              const NINE=['武方杰','孟庆军','张春雷','施波','李明钢','裴红伟','陈广','吴显东','沈玉文'];
              const isFull=m.attendees&&m.attendees.length===NINE.length&&NINE.every(n=>m.attendees.includes(n));
              const leaders=[];
              if(isFull){ leaders.push('总经理部成员'); }
              else{
                if(m.primary_leader) leaders.push(m.primary_leader);
                if(m.attendees) for(const a of m.attendees) if(!leaders.includes(a)) leaders.push(a);
              }
              return leaders.map(l=>`<span style="color:${LEADER_COLOR[l]||LEADER_COLOR['总经理部']||'#9e9e9e'}">● ${esc(l)}</span>`).join(' ');
            })()}</div>
            <div class="mini-loc">📍${fmtLoc(m.location)}</div>
          </div>`).join('')
        }
      </div>
    </div>`;
  }).join('');
}

function renderTbd() {
  // 待定会议: date=""
  const all = Object.values(scheduleData.days).flat();
  const tbds = all.filter(m => !m.date || m.status==='tbd');
  const container = document.getElementById('tbdSection');
  if (!tbds.length) { container.innerHTML=''; return; }
  container.innerHTML = `
    <div class="tbd-title">⏳ 待定会议 (${tbds.length})</div>
    ${tbds.map(m => `
    <div class="tbd-item" onclick="openModal('${m.id}')">
      <div class="tbd-item-title">${esc(m.title)}</div>
      <div class="tbd-item-att">👤 ${(m.attendees||[]).join('、')}</div>
    </div>`).join('')}
  `;
}

function buildCard(m) {
  const statusLabel = {now:'进行中',upcoming:'即将开始',past:'已结束',tbd:'待定'}[m.status]||'';
  // 收集所有领导(含主持人+参会人,去重)
  const allLeaders = [];
  // 参会人 = 9位标准领导全员 → 不展开，显示"总经理部成员"一项
  const NINE = ['孟庆军','张春雷','施波','李明钢','裴红伟','陈广','吴显东','沈玉文','武方杰'];
  // 检查是否包含全部9位领导（允许有额外人员如"各部门负责人"）
  const hasAllNine = NINE.every(n => m.attendees && m.attendees.includes(n));
  if (hasAllNine) {
    allLeaders.push('总经理部成员');
    // 如果有额外非标准领导，也显示出来
    if (m.attendees) {
      for (const a of m.attendees) {
        if (!NINE.includes(a) && !allLeaders.includes(a)) {
          allLeaders.push(a);
        }
      }
    }
  } else {
    if (m.primary_leader) allLeaders.push(m.primary_leader);
    if (m.attendees) {
      for (const a of m.attendees) {
        if (!allLeaders.includes(a)) allLeaders.push(a);
      }
    }
  }
  const leaderTags = allLeaders.map(l => {
    const c = LEADER_COLOR[l] || LEADER_COLOR['总经理部'] || '#9e9e9e';
    return `<span class="card-leader" style="color:${c}">● ${esc(l)}</span>`;
  }).join('');
  return `
  <div class="meeting-card ${m.status}" onclick="openModal('${m.id}')">
    <div class="meeting-card-main">
      <div class="card-time-col">
        <div class="card-time">${m.time}</div>
        <div class="card-duration">${m.duration}分钟</div>
      </div>
      <div class="card-title-col">
        <div class="card-title">${esc(m.title)}</div>
      </div>
      <div class="card-meta-col">
        <span class="card-badge ${m.status}">${statusLabel}</span>
        <div class="card-leaders">${leaderTags}</div>
      </div>
      <div class="card-location-col">
        <div class="card-location">📍 ${fmtLoc(m.location)}</div>
      </div>
    </div>
  </div>`;
}

// ── 表单 ──────────────────────────────────────────────────
function openModal(id=null) {
  editingId = id;
  document.getElementById('modalTitle').textContent = id ? '编辑会议' : '添加会议';
  document.getElementById('fTitle').value = '';
  document.getElementById('fDate').value = scheduleData.today.date;
  document.getElementById('fTime').value = '09:00';
  document.getElementById('fDuration').value = '60';
  document.getElementById('fLocation').value = '';
  document.getElementById('fPrimary').value = '武方杰';
  document.getElementById('fAttendees').value = '';
  document.getElementById('fDescription').value = '';
  if (id) {
    const all = Object.values(scheduleData.days).flat();
    const m = all.find(x => String(x.id)===String(id));
    if (m) {
      document.getElementById('fTitle').value      = m.title||'';
      document.getElementById('fDate').value      = m.date||'';
      document.getElementById('fTime').value     = m.time||'09:00';
      document.getElementById('fDuration').value = m.duration||60;
      document.getElementById('fLocation').value = m.location||'';
      document.getElementById('fPrimary').value   = m.primary_leader||'武方杰';
      document.getElementById('fAttendees').value= (m.attendees||[]).join(' ');
      document.getElementById('fDescription').value= m.description||'';
    }
  }
  document.getElementById('modalDeleteBtn').classList.toggle('hidden', !id);
  document.getElementById('modalOverlay').classList.remove('hidden');
}
function closeModal() {
  document.getElementById('modalOverlay').classList.add('hidden');
  editingId = null;
}
function deleteMeetingFromModal() {
  if (!editingId) return;
  deleteMeeting(editingId);
  closeModal();
}
async function saveMeeting() {
  const title = document.getElementById('fTitle').value.trim();
  const date  = document.getElementById('fDate').value;
  const time  = document.getElementById('fTime').value;
  if (!title) { showToast('请填写会议名称','error'); return; }
  const dayNames2 = ['周日','周一','周二','周三','周四','周五','周六'];
  const day_cn = date ? dayNames2[new Date(date+'T12:00:00').getDay()] : '';
  const payload = {
    title, date, day: day_cn, time,
    duration: parseInt(document.getElementById('fDuration').value)||60,
    location: document.getElementById('fLocation').value.trim(),
    primary_leader: document.getElementById('fPrimary').value,
    attendees: document.getElementById('fAttendees').value.trim().split(/[\s,,]+/).filter(Boolean),
    description: document.getElementById('fDescription').value.trim(),
    status: 'pending'
  };
  try {
    const url = editingId ? `/api/meetings/${editingId}` : '/api/meetings';
    const method = editingId ? 'PUT' : 'POST';
    await fetch(url, {method, headers:{'Content-Type':'application/json'},
                     body: JSON.stringify(payload)});
    showToast(editingId?'已更新':'已添加','success');
    closeModal();
  } catch(e) { showToast('保存失败','error'); }
}
async function deleteMeeting(id) {
  if (!confirm('确定删除?')) return;
  try {
    await fetch(`/api/meetings/${id}`, {method:'DELETE'});
    showToast('已删除','success');
  } catch(e) { showToast('删除失败','error'); }
}

// ── 倒计时 ───────────────────────────────────────────────
let countdownInterval = null;

function startCountdown() {
  if (countdownInterval) clearInterval(countdownInterval);
  updateCountdown();
  countdownInterval = setInterval(updateCountdown, 1000);
}

function updateCountdown() {
  const now = new Date();
  const today = scheduleData ? scheduleData.today.date : null;
  if (!today) return;

  // Find next upcoming meeting (any future meeting in the week)
  let nextMeeting = null;
  const allDays = scheduleData.days;
  for (const [d, ms] of Object.entries(allDays).sort()) {
    for (const m of (ms||[])) {
      if (!m.time) continue;
      const [h,min] = m.time.split(':').map(Number);
      const meetDt = new Date(d + 'T' + m.time + ':00');
      if (meetDt > now) {
        if (!nextMeeting || meetDt < new Date(nextMeeting._dt)) {
          nextMeeting = { ...m, _dt: meetDt.toISOString() };
        }
      }
    }
  }

  const hero = document.getElementById('countdownHero');
  const cdTitle = document.getElementById('cdTitle');
  const cdLoc = document.getElementById('cdLoc');
  const cdStart = document.getElementById('cdStart');
  const cdH = document.getElementById('cdH');
  const cdM = document.getElementById('cdM');
  const cdS = document.getElementById('cdS');

  if (!nextMeeting) {
    hero.className = 'countdown-hero';
    cdTitle.textContent = '今日会议已全部结束';
    cdLoc.textContent = '';
    cdStart.textContent = '';
    cdH.textContent = cdM.textContent = cdS.textContent = '-';
  } else {
    const diffMs = new Date(nextMeeting._dt) - now;
    const diffSec = Math.max(0, Math.floor(diffMs / 1000));
    const h = Math.floor(diffSec / 3600);
    const m = Math.floor((diffSec % 3600) / 60);
    const s = diffSec % 60;

    hero.className = 'countdown-hero show';
    if (h === 0 && m < 5) {
      hero.classList.add('soon');
    }
    cdTitle.textContent = (nextMeeting.title||'').substring(0, 28);
    cdLoc.textContent = nextMeeting.location || '地点待定';
    cdStart.textContent = nextMeeting.time;
    cdH.textContent = String(h).padStart(2,'0');
    cdM.textContent = String(m).padStart(2,'0');
    cdS.textContent = String(s).padStart(2,'0');

    // Also update card-level countdowns
    updateCardCountdowns(now);
  }
}

function updateCardCountdowns(now) {
  const today = scheduleData.today.date;
  const dayMap = (scheduleData.days[today]||[]);
  for (const m of dayMap) {
    if (!m.time) continue;
    const el = document.getElementById('cdcard_' + m.id);
    if (!el) continue;
    const meetDt = new Date(today + 'T' + m.time + ':00');
    const diffMs = meetDt - now;
    const diffSec = Math.floor(diffMs / 1000);

    if (diffMs < -m.duration*60*1000) {
      // past
      el.innerHTML = `<span class="cd-label">已结束 · ${formatDuration(m.duration)}</span>`;
    } else if (diffMs < 0) {
      // now
      const elapsed = Math.abs(Math.floor(diffMs / 1000));
      const em = Math.floor(elapsed/60), es = elapsed%60;
      el.innerHTML = `<span class="cd-time active">进行中</span><span class="cd-label">已过 ${em}分${es}秒</span>`;
    } else {
      // upcoming
      const total = diffSec;
      const h = Math.floor(total/3600);
      const mi = Math.floor((total%3600)/60);
      const se = total%60;
      const timeStr = h > 0
        ? `${h}:${String(mi).padStart(2,'0')}:${String(se).padStart(2,'0')}`
        : `${mi}:${String(se).padStart(2,'0')}`;
      const cls = h===0 && mi<5 ? 'urgent' : '';
      el.innerHTML = `<span class="cd-time ${cls}">距 ${timeStr}</span><span class="cd-label">后开始</span>`;
    }
  }
}

function formatDuration(min) {
  if (min>=60) return Math.floor(min/60)+'h'+((min%60)?min%60+'min':'');
  return min+'min';
}

// ── 工具 ──────────────────────────────────────────────────
function fmtLoc(loc) {
  if (!loc || loc === '待定') return '待定';
  loc = loc.trim();
  // 已经是北京/上海开头
  if (loc.startsWith('北京')) return loc;
  if (loc.startsWith('上海')) return loc;
  // 纯C开头(如 C305)→ 加北京
  if (/^C\d/.test(loc)) return '北京' + loc;
  // 其他保持原样
  return loc;
}
function formatEnd(t, dur) {
  try {
    const [h,m]=t.split(':').map(Number);
    const total=h*60+m+(dur||60);
    return `${String(Math.floor(total/60)%24).padStart(2,'0')}:${String(total%60).padStart(2,'0')}`;
  } catch{ return t; }
}
function esc(s) {
  if (!s) return '';
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
function showToast(msg, type='info') {
  const t = document.getElementById('toast');
  t.textContent = msg; t.className = `toast ${type} show`;
  setTimeout(()=>t.className='toast hide', 2500);
}

// ── 自动滚动 ──────────────────────────────────────────────
let autoScrollInterval = null;
let autoScrollDirection = 1; // 1=向下, -1=向上
let autoScrollPaused = false;
const SCROLL_SPEED = 0.3; // 像素/帧
const SCROLL_PAUSE_AT_BOTTOM = 2000; // 到底部停留毫秒

function startAutoScroll() {
  const container = document.querySelector('.today-meetings');
  if (!container) {
    console.log('AutoScroll: container not found');
    return;
  }

  // 检查是否需要滚动:1) 高度不够显示  2) 会议数量>=4(默认阈值)
  const needsScroll = container.scrollHeight > container.clientHeight;
  const meetingCount = container.querySelectorAll('.meeting-card').length;
  const forceScroll = meetingCount >= 4; // 会议多时强制滚动

  console.log('AutoScroll: meetings=' + meetingCount + ', heightOverflow=' + needsScroll);

  if (!needsScroll && !forceScroll) {
    console.log('AutoScroll: not needed');
    stopAutoScroll();
    return;
  }

  stopAutoScroll();
  runAutoScroll(container);
}

function runAutoScroll(container) {
  function scrollStep() {
    if (autoScrollPaused) {
      autoScrollInterval = requestAnimationFrame(scrollStep);
      return;
    }

    const maxScroll = container.scrollHeight - container.clientHeight;

    if (autoScrollDirection === 1) {
      // 向下滚动
      if (container.scrollTop >= maxScroll - 2) {
        // 到底部,暂停后反向
        autoScrollPaused = true;
        setTimeout(() => {
          autoScrollDirection = -1;
          autoScrollPaused = false;
        }, SCROLL_PAUSE_AT_BOTTOM);
      } else {
        container.scrollTop += SCROLL_SPEED;
      }
    } else {
      // 向上滚动
      if (container.scrollTop <= 2) {
        // 到顶部,暂停后反向
        autoScrollPaused = true;
        setTimeout(() => {
          autoScrollDirection = 1;
          autoScrollPaused = false;
        }, SCROLL_PAUSE_AT_BOTTOM);
      } else {
        container.scrollTop -= SCROLL_SPEED;
      }
    }

    autoScrollInterval = requestAnimationFrame(scrollStep);
  }

  autoScrollInterval = requestAnimationFrame(scrollStep);
  console.log('AutoScroll: started');
}

function stopAutoScroll() {
  if (autoScrollInterval) {
    cancelAnimationFrame(autoScrollInterval);
    autoScrollInterval = null;
  }
}

// 鼠标悬停时暂停滚动
function setupAutoScrollEvents() {
  const container = document.querySelector('.today-meetings');
  if (container) {
    container.addEventListener('mouseenter', () => { autoScrollPaused = true; });
    container.addEventListener('mouseleave', () => { autoScrollPaused = false; });
  }
}

init();
</script>
</body>
</html>
"""


import urllib.request
import json
from datetime import datetime

CACHE_FILE = BASE_DIR / "weather-cache.json"
WEATHER_CACHE_TTL = 300  # 5分钟缓存

def get_weather_icon(desc):
    desc = (desc or '').lower()
    if any(x in desc for x in ['雷暴', 'thunder']): return '⛈'
    if any(x in desc for x in ['雨', 'rain', 'drizzle']): return '🌧'
    if any(x in desc for x in ['雪', 'snow']): return '❄'
    if any(x in desc for x in ['云', 'cloud']): return '⛅'
    if any(x in desc for x in ['雾', 'fog', 'mist']): return '🌫'
    if any(x in desc for x in ['晴', 'sunny', 'clear']): return '☀️'
    return '🌤️'

def get_weather_for_city(city_code, city_name):
    """使用wttr.in获取天气"""
    url = f"https://wttr.in/{city_code}?format=j1"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=5) as r:
            data = json.loads(r.read())
        current = data.get("current_condition", [{}])[0]
        temp = current.get("temp_C", "N/A")
        feels = current.get("FeelsLikeC", "N/A")
        weather = current.get("weatherDesc", [{}])[0].get("value", "")
        return {"city": city_name, "temp": temp, "feels": feels, "weather": weather, "icon": get_weather_icon(weather)}
    except Exception as e:
        return {"city": city_name, "error": str(e)}

@app.get("/api/weather")
async def weather():
    # 检查缓存
    try:
        if CACHE_FILE.exists():
            import os
            age = os.path.getmtime(str(CACHE_FILE))
            if time.time() - age < WEATHER_CACHE_TTL:
                with open(CACHE_FILE) as f:
                    return json.loads(f.read())
    except:
        pass

    # 获取出差城市
    travel_cities = []
    try:
        with open(TRAVEL_FILE) as f:
            travel_data = json.load(f)
        today = datetime.now().strftime("%Y-%m-%d")
        for t in travel_data:
            if t.get("start_date", "") <= today <= t.get("end_date", ""):
                dest = t.get("destination", "")
                if dest not in travel_cities:
                    travel_cities.append(dest)
    except:
        pass

    # 城市列表
    city_map = {
        "北京": "Beijing", "上海": "Shanghai", "深圳": "Shenzhen",
        "重庆": "Chongqing", "广州": "Guangzhou", "杭州": "Hangzhou"
    }
    base_cities = ["北京", "上海", "深圳"]
    all_cities = base_cities + [c for c in travel_cities if c not in base_cities]

    cities_data = []
    for cn in all_cities:
        en = city_map.get(cn, cn)
        w = get_weather_for_city(en, cn)
        w["isTravel"] = cn in travel_cities
        cities_data.append(w)

    result = {"cities": cities_data, "updated": datetime.now().isoformat()}

    # 保存缓存
    try:
        with open(CACHE_FILE, 'w') as f:
            json.dump(result, f)
    except:
        pass

    return result


@app.get("/", response_class=HTMLResponse)
def index():
    try:
        with open(os.path.join(BASE_DIR, "home.html"), "r", encoding="utf-8") as f:
            return f.read()
    except:
        return HTML

@app.get("/board", response_class=HTMLResponse)
def board():
    return HTML


# ═══════════════════════════════════════════════════════════════
# 高风险作业任务管理模块
# ═══════════════════════════════════════════════════════════════

from typing import List, Dict, Optional as TypingOptional
from pydantic import BaseModel
import httpx
import hmac, hashlib, base64
import time as _time
from urllib.parse import quote

class HighRiskTaskCreate(BaseModel):
    date: str
    seq_no: int
    task_type: str
    task_time: str
    task_location: str
    task_content: str
    task_leader: str
    guardian: str
    is_approved: str

def load_highrisk_data() -> Dict:
    with open(HIGHRISK_DATA_FILE, 'r', encoding='utf-8') as f:
        return json.load(f)

def save_highrisk_data(data: Dict):
    with open(HIGHRISK_DATA_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def load_highrisk_config() -> Dict:
    with open(HIGHRISK_CONFIG_FILE, 'r', encoding='utf-8') as f:
        return json.load(f)

def save_highrisk_config(config: Dict):
    with open(HIGHRISK_CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(config, f, ensure_ascii=False, indent=2)

@app.get("/api/highrisk/tasks")
def get_highrisk_tasks(date: TypingOptional[str] = None, start_date: TypingOptional[str] = None, end_date: TypingOptional[str] = None):
    """获取高风险作业任务列表"""
    data = load_highrisk_data()
    tasks = data.get("records", [])
    
    if date:
        tasks = [t for t in tasks if t["date"] == date]
    elif start_date and end_date:
        tasks = [t for t in tasks if start_date <= t["date"] <= end_date]
    
    # 按日期降序，序号升序
    tasks.sort(key=lambda x: (-datetime.strptime(x["date"], "%Y-%m-%d").timestamp(), x["seq_no"]))
    
    return {"tasks": tasks, "total": len(tasks)}

@app.post("/api/highrisk/tasks")
def create_highrisk_task(task: HighRiskTaskCreate):
    """创建新任务"""
    data = load_highrisk_data()
    
    new_task = {
        "id": uuid.uuid4().hex[:8],
        "date": task.date,
        "seq_no": task.seq_no,
        "task_type": task.task_type,
        "task_time": task.task_time,
        "task_location": task.task_location,
        "task_content": task.task_content,
        "task_leader": task.task_leader,
        "guardian": task.guardian,
        "is_approved": task.is_approved,
        "created_at": datetime.now().isoformat(),
        "updated_at": datetime.now().isoformat()
    }
    
    data["records"].append(new_task)
    data["version"] = data.get("version", 0) + 1
    save_highrisk_data(data)
    
    return {"success": True, "task": new_task}

@app.delete("/api/highrisk/tasks/{task_id}")
def delete_highrisk_task(task_id: str):
    """删除任务"""
    data = load_highrisk_data()
    records = data.get("records", [])
    
    for i, task in enumerate(records):
        if task["id"] == task_id:
            del records[i]
            save_highrisk_data(data)
            return {"success": True}
    
    raise HTTPException(status_code=404, detail="Task not found")

@app.get("/api/highrisk/summary")
def get_highrisk_summary(days: int = 7):
    """获取最近N天的汇总统计"""
    data = load_highrisk_data()
    tasks = data.get("records", [])
    
    end_date = datetime.now()
    start_date = end_date - timedelta(days=days-1)
    
    date_list = []
    for i in range(days):
        d = (end_date - timedelta(days=i)).strftime("%Y-%m-%d")
        date_list.append(d)
    
    summary = {}
    for date_str in date_list:
        day_tasks = [t for t in tasks if t["date"] == date_str]
        summary[date_str] = {
            "count": len(day_tasks),
            "tasks": day_tasks,
            "approved_count": len([t for t in day_tasks if t["is_approved"] == "是"]),
            "pending_count": len([t for t in day_tasks if t["is_approved"] != "是"])
        }
    
    return {"summary": summary, "days": days}

async def _push_tasks(tasks, date):
    """渲染为纯文字逐行格式并推送到钉钉（text 类型，换行最稳）"""
    config = load_highrisk_config()
    webhook = config.get("dingtalk_webhook", "")
    if not webhook:
        return {"success": False, "message": "钉钉Webhook未配置"}
    secret = config.get("dingtalk_secret", "")
    if secret:
        timestamp = str(round(_time.time() * 1000))
        string_to_sign = f"{timestamp}\n{secret}"
        hmac_code = hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        sign = base64.b64encode(hmac_code).decode("utf-8")
        sep = "&" if "?" in webhook else "?"
        webhook = f"{webhook}{sep}timestamp={timestamp}&sign={quote(sign)}"
    title = f"高风险作业报备 - {date}"
    lines = [title, ""]
    for task in sorted(tasks, key=lambda x: x["seq_no"]):
        lines.append(f"【任务{task['seq_no']}】")
        lines.append(f"作业类型：{task['task_type']}")
        lines.append(f"作业时间：{task['task_time']}")
        lines.append(f"作业地点：{task['task_location']}")
        lines.append(f"作业内容：{task['task_content']}")
        lines.append(f"现场负责人：{task['task_leader']}")
        lines.append(f"监护人：{task['guardian']}")
        lines.append(f"流程完成：{task['is_approved']}")
        lines.append("")
    lines.append(f"共计 {len(tasks)} 项高风险作业")
    content = "\n".join(lines)
    async with httpx.AsyncClient() as client:
        payload = {"msgtype": "text", "text": {"content": content}}
        try:
            resp = await client.post(webhook, json=payload, timeout=30)
            result = resp.json()
            if result.get("errcode") == 0:
                return {"success": True, "message": f"已成功推送 {date} 的 {len(tasks)} 条记录到钉钉"}
            else:
                return {"success": False, "message": f"钉钉推送失败: {result}"}
        except Exception as e:
            return {"success": False, "message": f"推送异常: {str(e)}"}

async def _do_push(date: str) -> dict:
    data = load_highrisk_data()
    tasks = [t for t in data.get("records", []) if t["date"] == date]
    if not tasks:
        return {"success": False, "message": f"{date} 无高风险作业记录"}
    result = await _push_tasks(tasks, date)
    if result.get("success"):
        config = load_highrisk_config()
        config["last_push_date"] = date
        save_highrisk_config(config)
    return result


@app.post("/api/highrisk/dingtalk/push")
async def push_highrisk_to_dingtalk(date: TypingOptional[str] = None):
    """手动推送指定日期的数据到钉钉"""
    if not date:
        date = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    return await _do_push(date)


class HighRiskConfigUpdate(BaseModel):
    dingtalk_webhook: str = ""
    dingtalk_secret: str = ""
    auto_push_time: str = "08:30"

@app.get("/api/highrisk/config")
def get_highrisk_config():
    """获取钉钉配置（不含明文密钥）"""
    config = load_highrisk_config()
    return {
        "dingtalk_webhook_set": bool(config.get("dingtalk_webhook", "")),
        "dingtalk_secret_set": bool(config.get("dingtalk_secret", "")),
        "auto_push_time": config.get("auto_push_time", "08:30"),
        "last_push_date": config.get("last_push_date", "")
    }

@app.post("/api/highrisk/config")
def update_highrisk_config(cfg: HighRiskConfigUpdate):
    """保存钉钉配置"""
    config = load_highrisk_config()
    config["dingtalk_webhook"] = cfg.dingtalk_webhook.strip()
    if cfg.dingtalk_secret:
        config["dingtalk_secret"] = cfg.dingtalk_secret.strip()
    config["auto_push_time"] = cfg.auto_push_time
    save_highrisk_config(config)
    return {"success": True, "message": "钉钉配置已保存"}

# ── 每日定时自动推送（auto_push_time）──
auto_push_state = {"last_date": "", "pushed_ids": set()}

async def auto_push_loop():
    """每天 auto_push_time 起推送当天任务；之后若有新增任务则补推（当天不重复）"""
    while True:
        try:
            await asyncio.sleep(30)
            config = load_highrisk_config()
            if not config.get("dingtalk_webhook", ""):
                continue
            push_time = config.get("auto_push_time", "18:30") or "18:30"
            now = datetime.now()
            today_str = now.strftime("%Y-%m-%d")

            # 跨天：重置，并从持久化恢复当天已推送 id（防止重启后重复推送）
            if auto_push_state["last_date"] != today_str:
                auto_push_state["last_date"] = today_str
                if config.get("auto_pushed_date") == today_str:
                    auto_push_state["pushed_ids"] = set(config.get("auto_pushed_ids", []))
                else:
                    auto_push_state["pushed_ids"] = set()
                    config["auto_pushed_date"] = today_str
                    config["auto_pushed_ids"] = []
                    save_highrisk_config(config)

            if not push_time:
                continue
            try:
                hh, mm = str(push_time).split(":")
                target = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
            except Exception:
                target = now.replace(hour=18, minute=30, second=0, microsecond=0)

            if now < target:
                continue

            data = load_highrisk_data()
            tasks = [t for t in data.get("records", []) if t["date"] == today_str]
            if not tasks:
                continue

            new_tasks = [t for t in tasks if t["id"] not in auto_push_state["pushed_ids"]]
            if not new_tasks:
                continue

            result = await _push_tasks(new_tasks, today_str)
            print(f"定时推送 {today_str}（新增 {len(new_tasks)} 项）：{result}", flush=True)
            for t in new_tasks:
                auto_push_state["pushed_ids"].add(t["id"])
            config = load_highrisk_config()
            config["last_push_date"] = today_str
            config["auto_pushed_date"] = today_str
            config["auto_pushed_ids"] = list(auto_push_state["pushed_ids"])
            save_highrisk_config(config)
        except Exception as e:
            print(f"定时推送异常：{e}", flush=True)
            await asyncio.sleep(5)

@app.on_event("startup")
async def _start_auto_push():
    asyncio.create_task(auto_push_loop())

# 高风险作业页面路由
@app.get("/highrisk/daily", response_class=HTMLResponse)
def highrisk_daily():
    """每日填报页面"""
    html_path = BASE_DIR / "highrisk-daily.html"
    if html_path.exists():
        with open(html_path, 'r', encoding='utf-8') as f:
            return f.read()
    return HTMLResponse(content="<h1>页面文件不存在</h1>", status_code=404)

@app.get("/highrisk/dashboard", response_class=HTMLResponse)
def highrisk_dashboard():
    """汇总看板页面"""
    html_path = BASE_DIR / "highrisk-dashboard.html"
    if html_path.exists():
        with open(html_path, 'r', encoding='utf-8') as f:
            return f.read()
    return HTMLResponse(content="<h1>页面文件不存在</h1>", status_code=404)


if __name__ == "__main__":
    import os
    port = int(os.environ.get("PORT", 5188))
    print(f"🚀 广利核日程看板 v2 启动...")
    print(f"📍 http://localhost:{port}")
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="warning")
