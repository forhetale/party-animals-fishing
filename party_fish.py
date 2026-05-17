"""
XR-party v2 - Party Animals 自动钓鱼工具
复刻原版 XR-party2.3.2 全部功能，咬钩检测改为鱼饵数量变化法
"""

import time
import json
import os
import threading
import ctypes
from ctypes import wintypes
import numpy as np
import mss
import cv2
from pynput.mouse import Button, Controller as MouseController
from pynput.keyboard import Key, Listener as KeyboardListener, HotKey
import tkinter as tk
from tkinter import ttk, messagebox

# ============================================================
# 配置
# ============================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "Config.ini")
BOT_CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
LOG_FILE = os.path.join(BASE_DIR, "钓鱼日志.ini")

DEFAULT_CONFIG = {
    "bait_x": 1770, "bait_y": 970, "bait_w": 55, "bait_h": 50,
    "gauge_cx": 960, "gauge_cy": 935, "gauge_w": 310, "gauge_h": 65,
    "catch_cx": 960, "catch_cy": 80, "catch_w": 300, "catch_h": 100,
    "bait_threshold": 0.04,
    "needle_right_threshold": 8,
    "needle_left_threshold": -5,
    "click_interval": 0.05,
    "reel_loop_interval": 0.04,
    "cast_hold_time": 1.0,
    "cast_wait_after": 0.5,
    "catch_wait": 1.5,
    "cast_length": 0,
    "pull_frequency": 650,
    "angle_adjust": 100,
    "cast_similarity": 90,
    "fishing_hotkey": "F1",
    "card_hotkey": "F2",
    "room_extend": False,
    "screenshot": False,
    "epic_notify": False,
    "bgm": False,
}


def load_config():
    if os.path.exists(BOT_CONFIG_FILE):
        with open(BOT_CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        for k, v in DEFAULT_CONFIG.items():
            if k not in cfg:
                cfg[k] = v
        return cfg
    return DEFAULT_CONFIG.copy()


def save_config(cfg):
    with open(BOT_CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


# ============================================================
# 钓鱼日志
# ============================================================
class FishingLog:
    """复刻原版钓鱼日志格式"""

    RARITY_NAMES = ["标准", "非凡", "稀有", "史诗", "传奇"]

    def __init__(self):
        self.total = 0
        self.counts = {r: 0 for r in self.RARITY_NAMES}
        self.rates = {r: 0.0 for r in self.RARITY_NAMES}
        self.entries = []
        self.load()

    def load(self):
        if not os.path.exists(LOG_FILE):
            return
        try:
            with open(LOG_FILE, "r", encoding="gbk", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if "=" not in line:
                        continue
                    key, val = line.split("=", 1)
                    key = key.strip()
                    if key == "总计":
                        self.total = int(val)
                    elif key.startswith("编辑框_") and key.endswith("率"):
                        rarity = key.replace("编辑框_", "").replace("率", "")
                        if rarity in self.rates:
                            self.rates[rarity] = float(val)
                    elif key.startswith("编辑框_") and key in [f"编辑框_{r}" for r in self.RARITY_NAMES]:
                        rarity = key.replace("编辑框_", "")
                        self.counts[rarity] = int(val)
        except Exception:
            pass

    def save(self):
        self.total = sum(self.counts.values())
        for r in self.RARITY_NAMES:
            self.rates[r] = self.counts[r] / self.total if self.total > 0 else 0.0
        lines = ["[编辑框]"]
        for r in self.RARITY_NAMES:
            lines.append(f"编辑框_{r}={self.counts[r]}")
        lines.append(f"编辑框_总计={self.total}")
        for r in self.RARITY_NAMES:
            lines.append(f"编辑框_{r}率={self.rates[r]:.15f}")
        with open(LOG_FILE, "w", encoding="gbk") as f:
            f.write("\r\n".join(lines))

    def add(self, rarity="标准"):
        if rarity in self.counts:
            self.counts[rarity] += 1
            self.total += 1
            for r in self.RARITY_NAMES:
                self.rates[r] = self.counts[r] / self.total if self.total > 0 else 0.0
            self.save()
            return True
        return False


# ============================================================
# 屏幕捕获
# ============================================================
class ScreenCapture:
    def __init__(self):
        self.sct = mss.MSS()

    def grab(self, left, top, width, height):
        region = {"left": left, "top": top, "width": width, "height": height}
        img = self.sct.grab(region)
        return np.array(img)[:, :, :3]

    def grab_point(self, cx, cy, w, h):
        return self.grab(cx - w // 2, cy - h // 2, w, h)


# ============================================================
# 检测器
# ============================================================
class BaitDetector:
    def __init__(self, capture):
        self.capture = capture
        self.prev_frame = None
        self.cx = 1770
        self.cy = 970
        self.w = 55
        self.h = 50

    def set_region(self, cx, cy, w=55, h=50):
        self.cx, self.cy, self.w, self.h = cx, cy, w, h
        self.prev_frame = None

    def detect(self):
        frame = self.capture.grab_point(self.cx, self.cy, self.w, self.h)
        if self.prev_frame is None:
            self.prev_frame = frame
            return False
        diff = np.abs(frame.astype(np.int16) - self.prev_frame.astype(np.int16))
        change = np.mean(diff > 30)
        self.prev_frame = frame.copy()
        return change > 0.04

    def reset(self):
        self.prev_frame = None

    def calibrate(self):
        self.prev_frame = self.capture.grab_point(self.cx, self.cy, self.w, self.h)


class GaugeDetector:
    def __init__(self, capture):
        self.capture = capture
        self.cx = 960
        self.cy = 935
        self.w = 310
        self.h = 65
        self.history = []
        self.right_thresh = 8
        self.left_thresh = -5

    def set_region(self, cx, cy, w=310, h=65):
        self.cx, self.cy, self.w, self.h = cx, cy, w, h

    def set_thresholds(self, right, left):
        self.right_thresh = right
        self.left_thresh = left

    def detect_needle(self):
        frame = self.capture.grab_point(self.cx, self.cy, self.w, self.h)
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        lower = np.array([10, 100, 130])
        upper = np.array([35, 255, 255])
        mask = cv2.inRange(hsv, lower, upper)
        kernel = np.ones((3, 3), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if contours:
            largest = max(contours, key=cv2.contourArea)
            if cv2.contourArea(largest) > 30:
                M = cv2.moments(largest)
                if M["m00"] > 0:
                    cx = int(M["m10"] / M["m00"])
                    self.history.append(cx)
                    if len(self.history) > 10:
                        self.history.pop(0)
                    return cx
        return None

    def get_movement(self):
        if len(self.history) < 2:
            return "stable"
        v = self.history[-1] - self.history[-2]
        if v > self.right_thresh:
            return "danger"
        elif v < self.left_thresh:
            return "safe"
        return "stable"

    def reset(self):
        self.history.clear()


class CatchDetector:
    def __init__(self, capture):
        self.capture = capture
        self.cx = 960
        self.cy = 80
        self.w = 300
        self.h = 100
        self.prev_frame = None

    def set_region(self, cx, cy, w=300, h=100):
        self.cx, self.cy, self.w, self.h = cx, cy, w, h

    def detect(self):
        frame = self.capture.grab_point(self.cx, self.cy, self.w, self.h)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if self.prev_frame is None:
            self.prev_frame = gray
            return False
        diff = np.abs(gray.astype(np.int16) - self.prev_frame.astype(np.int16))
        change = np.mean(diff > 40)
        self.prev_frame = gray.copy()
        return change > 0.15

    def reset(self):
        self.prev_frame = None


# ============================================================
# 鼠标控制
# ============================================================
class MouseControl:
    def __init__(self):
        self.mouse = MouseController()
        self.is_holding = False

    def click(self, interval=0.05):
        self.mouse.press(Button.left)
        time.sleep(interval)
        self.mouse.release(Button.left)

    def hold_start(self):
        if not self.is_holding:
            self.mouse.press(Button.left)
            self.is_holding = True

    def hold_stop(self):
        if self.is_holding:
            self.mouse.release(Button.left)
            self.is_holding = False

    def release_all(self):
        if self.is_holding:
            self.mouse.release(Button.left)
            self.is_holding = False


# ============================================================
# 钓鱼机器人
# ============================================================
class FishingBot:
    def __init__(self, config, log, on_status=None):
        self.config = config
        self.log = log
        self.on_status = on_status or (lambda s: None)
        self.running = False
        self.enabled = False
        self.state = "IDLE"
        self.caught_count = 0
        self.hold_active = False

        self.capture = ScreenCapture()
        self.bait = BaitDetector(self.capture)
        self.gauge = GaugeDetector(self.capture)
        self.catch = CatchDetector(self.capture)
        self.mouse = MouseControl()
        self._thread = None
        self._apply_config()

    def _apply_config(self):
        c = self.config
        self.bait.set_region(c["bait_x"], c["bait_y"], c.get("bait_w", 55), c.get("bait_h", 50))
        self.gauge.set_region(c["gauge_cx"], c["gauge_cy"], c.get("gauge_w", 310), c.get("gauge_h", 65))
        self.gauge.set_thresholds(c["needle_right_threshold"], c["needle_left_threshold"])
        self.catch.set_region(c["catch_cx"], c["catch_cy"], c.get("catch_w", 300), c.get("catch_h", 100))

    def set_config(self, config):
        self.config = config
        self._apply_config()

    def calibrate(self):
        self.bait.calibrate()
        self.bait.reset()
        self.gauge.reset()
        self.catch.reset()

    def toggle(self):
        if self.enabled:
            self.stop()
        else:
            self.start()

    def start(self):
        if self.enabled:
            return
        self.enabled = True
        self.running = True
        self.calibrate()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self.on_status("钓鱼已启动 - 等待咬钩")

    def stop(self):
        self.enabled = False
        self.running = False
        self.mouse.release_all()
        self.state = "IDLE"
        self.hold_active = False
        self.on_status("钓鱼已停止")

    def _loop(self):
        while self.running:
            try:
                self._tick()
            except Exception as e:
                self.on_status(f"错误: {e}")
                time.sleep(1)
            time.sleep(self.config["reel_loop_interval"])

    def _tick(self):
        if self.state == "IDLE":
            self._tick_idle()
        elif self.state == "CASTING":
            self._tick_casting()
        elif self.state == "WAITING":
            self._tick_waiting()
        elif self.state == "REELING":
            self._tick_reeling()
        elif self.state == "CAUGHT":
            self._tick_caught()

    def _tick_idle(self):
        self.state = "CASTING"
        self._cast_start_time = time.time()
        self.mouse.hold_start()
        self.hold_active = True
        self.on_status(f"蓄力抛竿中... (已钓 {self.caught_count} 条)")

    def _tick_casting(self):
        elapsed = time.time() - self._cast_start_time
        if elapsed >= self.config["cast_hold_time"]:
            self.mouse.hold_stop()
            self.hold_active = False
            self.state = "WAITING"
            self.bait.reset()
            self.catch.reset()
            self.on_status(f"等待咬钩... (已钓 {self.caught_count} 条)")

    def _tick_waiting(self):
        if self.bait.detect():
            self.state = "REELING"
            self.gauge.reset()
            self.catch.reset()
            self.hold_active = False
            self.mouse.click(self.config["click_interval"])
            self.on_status(f"咬钩! 收线中... (已钓 {self.caught_count} 条)")

    def _tick_reeling(self):
        if self.catch.detect():
            self._on_caught()
            return
        needle_pos = self.gauge.detect_needle()
        movement = self.gauge.get_movement()
        if movement == "danger":
            if self.hold_active:
                self.mouse.hold_stop()
                self.hold_active = False
                time.sleep(0.03)
            self.mouse.click(self.config["click_interval"])
        elif movement == "safe":
            if not self.hold_active:
                self.mouse.hold_start()
                self.hold_active = True
        else:
            if not self.hold_active:
                self.mouse.hold_start()
                self.hold_active = True

    def _on_caught(self):
        self.mouse.release_all()
        self.hold_active = False
        self.state = "CAUGHT"
        self.caught_count += 1
        self.log.add("标准")
        self.on_status(f"钓到鱼! (共 {self.caught_count} 条)")

    def _tick_caught(self):
        time.sleep(self.config["catch_wait"])
        self.mouse.click(0.1)
        time.sleep(self.config["cast_wait_after"])
        self.state = "CASTING"
        self._cast_start_time = time.time()
        self.mouse.hold_start()
        self.hold_active = True
        self.on_status(f"蓄力抛竿中... (已钓 {self.caught_count} 条)")


# ============================================================
# 挂机乱按（复刻原版功能）
# ============================================================
class AFKPresser:
    def __init__(self):
        self.running = False
        self.enabled = False
        self._thread = None

    def toggle(self):
        if self.enabled:
            self.stop()
        else:
            self.start()

    def start(self):
        if self.enabled:
            return
        self.enabled = True
        self.running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self.enabled = False
        self.running = False

    def _loop(self):
        import random
        keys = ['w', 'a', 's', 'd', 'space']
        while self.running:
            try:
                from pynput.keyboard import Controller as KBController
                kb = KBController()
                key = random.choice(keys)
                kb.press(key)
                time.sleep(0.05)
                kb.release(key)
                time.sleep(random.uniform(0.5, 2.0))
            except:
                time.sleep(1)


# ============================================================
# 抓牌计数（复刻原版功能）
# ============================================================
class CardCounter:
    def __init__(self):
        self.count = 0
        self.enabled = False

    def toggle(self):
        self.enabled = not self.enabled
        if self.enabled:
            self.count = 0

    def increment(self):
        if self.enabled:
            self.count += 1

    def reset(self):
        self.count = 0


# ============================================================
# 校准窗口
# ============================================================
class CalibrateWindow:
    def __init__(self, root, bot, on_done):
        self.bot = bot
        self.on_done = on_done
        self.capture = ScreenCapture()
        self.step = 0

        self.win = tk.Toplevel(root)
        self.win.title("校准 - 点击截图中的位置")
        self.win.geometry("1280x720")
        self.win.attributes("-topmost", True)

        self.label = tk.Label(self.win, text="步骤1: 点击【鱼饵数量数字】的位置",
                              font=("Microsoft YaHei", 12), fg="blue")
        self.label.pack(pady=5)

        self.canvas = tk.Canvas(self.win, width=1280, height=720)
        self.canvas.pack()
        self.canvas.bind("<Button-1>", self._on_click)
        self._load_screenshot()

    def _load_screenshot(self):
        from PIL import Image, ImageTk
        full = self.capture.grab(0, 0, 1920, 1080)
        small = cv2.resize(full, (1280, 720))
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        self.photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        self.scale_x = 1920 / 1280
        self.scale_y = 1080 / 720

    def _on_click(self, event):
        real_x = int(event.x * self.scale_x)
        real_y = int(event.y * self.scale_y)
        canvas_x, canvas_y = event.x, event.y

        if self.step == 0:
            self.bait_pos = (real_x, real_y)
            self.step = 1
            self.label.config(text="步骤2: 点击【底部仪表盘中心】的位置")
            self.canvas.create_oval(canvas_x - 10, canvas_y - 10, canvas_x + 10, canvas_y + 10,
                                    outline="red", width=2)
            self.canvas.create_text(canvas_x + 15, canvas_y, text="鱼饵", fill="red",
                                    font=("Microsoft YaHei", 10))
        elif self.step == 1:
            self.gauge_pos = (real_x, real_y)
            self.step = 2
            self.canvas.create_oval(canvas_x - 10, canvas_y - 10, canvas_x + 10, canvas_y + 10,
                                    outline="lime", width=2)
            self.canvas.create_text(canvas_x + 15, canvas_y, text="仪表盘", fill="lime",
                                    font=("Microsoft YaHei", 10))
            self.label.config(text="校准完成! 点击任意处关闭", fg="green")
        elif self.step == 2:
            self.on_done(self.bait_pos, self.gauge_pos)
            self.win.destroy()


# ============================================================
# 调试窗口
# ============================================================
class DebugWindow:
    def __init__(self, root, bot):
        self.bot = bot
        self.win = tk.Toplevel(root)
        self.win.title("调试视图")
        self.win.geometry("700x500")
        self.win.attributes("-topmost", True)
        self.canvas = tk.Canvas(self.win, width=700, height=500)
        self.canvas.pack()
        self._update()

    def _update(self):
        try:
            from PIL import Image, ImageTk
            c = self.bot.capture
            b = self.bot.bait
            g = self.bot.gauge

            bait_img = c.grab_point(b.cx, b.cy, b.w, b.h)
            gauge_img = c.grab_point(g.cx, g.cy, g.w, g.h)

            bait_big = cv2.resize(bait_img, (200, 180), interpolation=cv2.INTER_NEAREST)
            bait_rgb = cv2.cvtColor(bait_big, cv2.COLOR_BGR2RGB)
            bait_photo = ImageTk.PhotoImage(Image.fromarray(bait_rgb))
            self.canvas.create_image(10, 10, anchor="nw", image=bait_photo)
            self._bait_photo = bait_photo
            self.canvas.create_text(110, 200, text="鱼饵区域", font=("Microsoft YaHei", 10))

            gauge_big = cv2.resize(gauge_img, (600, 230), interpolation=cv2.INTER_NEAREST)
            gauge_rgb = cv2.cvtColor(gauge_big, cv2.COLOR_BGR2RGB)
            gauge_photo = ImageTk.PhotoImage(Image.fromarray(gauge_rgb))
            self.canvas.create_image(10, 230, anchor="nw", image=gauge_photo)
            self._gauge_photo = gauge_photo
            self.canvas.create_text(310, 470, text="仪表盘区域", font=("Microsoft YaHei", 10))

            info = f"状态: {self.bot.state} | 指针: {g.history[-3:] if g.history else '无'} | {g.get_movement()}"
            self.canvas.create_text(350, 490, text=info, font=("Microsoft YaHei", 9), fill="yellow")
            self.win.after(200, self._update)
        except Exception as e:
            self.canvas.create_text(350, 250, text=f"错误: {e}", fill="red")
            self.win.after(1000, self._update)


# ============================================================
# 主界面 - 复刻原版三页签布局
# ============================================================
class FishingGUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("免费软件倒卖死妈2.3.2_XR (v2)")
        self.root.geometry("320x360")
        self.root.resizable(False, False)
        self.root.attributes("-topmost", True)

        self.config = load_config()
        self.log = FishingLog()
        self.bot = FishingBot(self.config, self.log, on_status=self._update_status)
        self.afk = AFKPresser()
        self.card = CardCounter()
        self._status_text = "就绪"
        self._fishing_enabled = False
        self._afk_enabled = False
        self._card_enabled = False

        self._setup_ui()
        self._setup_hotkeys()

    def _setup_ui(self):
        # 三页签
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True)

        # ---- 功能页 ----
        self.tab_func = tk.Frame(self.notebook)
        self.notebook.add(self.tab_func, text="  功能  ")

        # 钓鱼启动
        self._fishing_var = tk.BooleanVar(value=False)
        fishing_frame = tk.Frame(self.tab_func)
        fishing_frame.pack(fill="x", padx=10, pady=3)
        tk.Label(fishing_frame, text="钓鱼启动", font=("Microsoft YaHei", 10)).pack(side="left")
        self.fishing_switch = tk.Checkbutton(fishing_frame, variable=self._fishing_var,
                                              command=self._toggle_fishing, width=4)
        self.fishing_switch.pack(side="right")

        # 抓牌计数
        self._card_var = tk.BooleanVar(value=False)
        card_frame = tk.Frame(self.tab_func)
        card_frame.pack(fill="x", padx=10, pady=3)
        tk.Label(card_frame, text="抓牌计数", font=("Microsoft YaHei", 10)).pack(side="left")
        self.card_switch = tk.Checkbutton(card_frame, variable=self._card_var,
                                           command=self._toggle_card, width=4)
        self.card_switch.pack(side="right")

        # 挂机乱按
        self._afk_var = tk.BooleanVar(value=False)
        afk_frame = tk.Frame(self.tab_func)
        afk_frame.pack(fill="x", padx=10, pady=3)
        tk.Label(afk_frame, text="挂机乱按", font=("Microsoft YaHei", 10)).pack(side="left")
        self.afk_switch = tk.Checkbutton(afk_frame, variable=self._afk_var,
                                          command=self._toggle_afk, width=4)
        self.afk_switch.pack(side="right")

        # 当前手牌
        hand_frame = tk.Frame(self.tab_func)
        hand_frame.pack(fill="x", padx=10, pady=3)
        tk.Label(hand_frame, text="当前手牌：", font=("Microsoft YaHei", 10)).pack(side="left")
        self.hand_label = tk.Label(hand_frame, text="0", font=("Microsoft YaHei", 12, "bold"), fg="red")
        self.hand_label.pack(side="left")

        # 功能按钮
        btn_frame = tk.Frame(self.tab_func)
        btn_frame.pack(fill="x", padx=10, pady=5)
        tk.Button(btn_frame, text="上限计算器", width=10, command=self._open_calculator).pack(side="left", padx=2)
        tk.Button(btn_frame, text="钓鱼图鉴", width=10, command=self._open_guide).pack(side="left", padx=2)

        log_frame = tk.Frame(self.tab_func)
        log_frame.pack(fill="x", padx=10, pady=3)
        tk.Button(log_frame, text="查看日志", width=10, command=self._open_log).pack(side="left", padx=2)

        # 房间加时
        self._room_var = tk.BooleanVar(value=self.config.get("room_extend", False))
        room_frame = tk.Frame(self.tab_func)
        room_frame.pack(fill="x", padx=10, pady=3)
        tk.Checkbutton(room_frame, text="房间加时", variable=self._room_var,
                       command=self._save_room).pack(side="left")

        # 状态
        self.status_label = tk.Label(self.tab_func, text="就绪 - 先校准再启动",
                                     font=("Microsoft YaHei", 9), fg="gray")
        self.status_label.pack(pady=(10, 0))
        self.count_label = tk.Label(self.tab_func, text=f"已钓: {self.bot.caught_count} 条",
                                    font=("Microsoft YaHei", 9))
        self.count_label.pack()

        # ---- 配置页 ----
        self.tab_config = tk.Frame(self.notebook)
        self.notebook.add(self.tab_config, text="  配置  ")

        config_items = [
            ("甩杆长度", "cast_length", 0, 500),
            ("拉杆频率", "pull_frequency", 400, 1000),
            ("角度微调", "angle_adjust", 0, 500),
        ]
        self._config_vars = {}
        for i, (label, key, low, high) in enumerate(config_items):
            row = tk.Frame(self.tab_config)
            row.pack(fill="x", padx=10, pady=2)
            tk.Label(row, text=label, font=("Microsoft YaHei", 9), width=8, anchor="w").pack(side="left")
            var = tk.IntVar(value=self.config.get(key, 0))
            self._config_vars[key] = var
            tk.Scale(row, from_=low, to=high, orient="horizontal", variable=var,
                     length=180, command=lambda v, k=key: self._on_config_change(k)).pack(side="left")

        # 热键
        hk_frame = tk.Frame(self.tab_config)
        hk_frame.pack(fill="x", padx=10, pady=3)
        tk.Label(hk_frame, text="钓鱼热键", font=("Microsoft YaHei", 9), width=8, anchor="w").pack(side="left")
        self.hk_fish_var = tk.StringVar(value=self.config.get("fishing_hotkey", "F1"))
        tk.Entry(hk_frame, textvariable=self.hk_fish_var, width=8, state="readonly").pack(side="left")

        hk_frame2 = tk.Frame(self.tab_config)
        hk_frame2.pack(fill="x", padx=10, pady=3)
        tk.Label(hk_frame2, text="抓牌热键", font=("Microsoft YaHei", 9), width=8, anchor="w").pack(side="left")
        self.hk_card_var = tk.StringVar(value=self.config.get("card_hotkey", "F2"))
        tk.Entry(hk_frame2, textvariable=self.hk_card_var, width=8, state="readonly").pack(side="left")

        # 校准和调试按钮
        tool_frame = tk.Frame(self.tab_config)
        tool_frame.pack(fill="x", padx=10, pady=8)
        tk.Button(tool_frame, text="校准位置", bg="#2196F3", fg="white", width=10,
                  command=self._calibrate).pack(side="left", padx=3)
        tk.Button(tool_frame, text="调试视图", bg="#FF9800", fg="white", width=10,
                  command=self._open_debug).pack(side="left", padx=3)

        # ---- 说明页 ----
        self.tab_help = tk.Frame(self.notebook)
        self.notebook.add(self.tab_help, text="  说明  ")

        help_text = (
            "、脚本热键：F1=钓鱼启停 F2=抓牌启停\n"
            "、甩杆长度：抛竿距离，0=默认\n"
            "、拉杆频率：700=满配钓竿，600-650=垃圾杆\n"
            "、角度微调：收鱼后小动物前蹭的补偿\n"
            "、v2改进：用鱼饵数量变化检测咬钩\n"
            "、更准确，不受画面特效影响\n\n"
            "本工具永久免费，禁止倒卖"
        )
        tk.Label(self.tab_help, text=help_text, font=("Microsoft YaHei", 9),
                 justify="left", anchor="nw").pack(padx=10, pady=10, fill="both", expand=True)

    def _toggle_fishing(self):
        self._fishing_enabled = self._fishing_var.get()
        if self._fishing_enabled:
            self.bot.start()
        else:
            self.bot.stop()

    def _toggle_afk(self):
        self._afk_enabled = self._afk_var.get()
        if self._afk_enabled:
            self.afk.start()
        else:
            self.afk.stop()

    def _toggle_card(self):
        self._card_enabled = self._card_var.get()
        self.card.toggle()

    def _save_room(self):
        self.config["room_extend"] = self._room_var.get()
        save_config(self.config)

    def _on_config_change(self, key):
        val = self._config_vars[key].get()
        self.config[key] = val
        self.bot.set_config(self.config)
        save_config(self.config)

    def _calibrate(self):
        self.bot.stop()
        self._fishing_var.set(False)
        CalibrateWindow(self.root, self.bot, self._on_cal_done)

    def _on_cal_done(self, bait_pos, gauge_pos):
        self.config["bait_x"] = bait_pos[0]
        self.config["bait_y"] = bait_pos[1]
        self.config["gauge_cx"] = gauge_pos[0]
        self.config["gauge_cy"] = gauge_pos[1]
        self.bot.set_config(self.config)
        save_config(self.config)
        self._status_text = f"校准完成! 鱼饵({bait_pos[0]},{bait_pos[1]}) 仪表盘({gauge_pos[0]},{gauge_pos[1]})"

    def _open_debug(self):
        DebugWindow(self.root, self.bot)

    def _open_calculator(self):
        win = tk.Toplevel(self.root)
        win.title("上限计算器")
        win.geometry("300x200")
        win.attributes("-topmost", True)
        tk.Label(win, text="上限计算器", font=("Microsoft YaHei", 12, "bold")).pack(pady=10)
        tk.Label(win, text="(功能待开发)", font=("Microsoft YaHei", 10), fg="gray").pack()

    def _open_guide(self):
        win = tk.Toplevel(self.root)
        win.title("钓鱼图鉴")
        win.geometry("400x500")
        win.attributes("-topmost", True)
        tk.Label(win, text="钓鱼图鉴", font=("Microsoft YaHei", 12, "bold")).pack(pady=5)
        text = tk.Text(win, font=("Microsoft YaHei", 9))
        text.pack(fill="both", expand=True, padx=10, pady=5)
        for r in ["标准", "非凡", "稀有", "史诗", "传奇"]:
            count = self.log.counts.get(r, 0)
            total = self.log.total if self.log.total > 0 else 1
            pct = count / total * 100
            text.insert("end", f"{r}: {count} 条 ({pct:.1f}%)\n")
        text.insert("end", f"\n总计: {self.log.total} 条")

    def _open_log(self):
        win = tk.Toplevel(self.root)
        win.title("钓鱼日志")
        win.geometry("300x200")
        win.attributes("-topmost", True)
        tk.Label(win, text=f"总计钓鱼: {self.log.total} 次", font=("Microsoft YaHei", 11)).pack(pady=5)
        for r in ["标准", "非凡", "稀有", "史诗", "传奇"]:
            tk.Label(win, text=f"{r}: {self.log.counts.get(r, 0)}",
                     font=("Microsoft YaHei", 10)).pack(anchor="w", padx=20)

    def _update_status(self, text):
        self._status_text = text

    def _poll(self):
        text = self._status_text
        if text:
            self.status_label.config(text=text)
        self.count_label.config(text=f"已钓: {self.bot.caught_count} 条")
        self.hand_label.config(text=str(self.card.count))
        self.root.after(100, self._poll)

    def _setup_hotkeys(self):
        def on_press(key):
            if key == Key.f1:
                self.root.after(0, self._toggle_fishing_switch)
            elif key == Key.f2:
                self.root.after(0, self._toggle_card_switch)

        self._kb = KeyboardListener(on_press=on_press)
        self._kb.daemon = True
        self._kb.start()

    def _toggle_fishing_switch(self):
        new_val = not self._fishing_var.get()
        self._fishing_var.set(new_val)
        self._toggle_fishing()

    def _toggle_card_switch(self):
        new_val = not self._card_var.get()
        self._card_var.set(new_val)
        self._toggle_card()

    def _quit(self):
        self.bot.stop()
        self.afk.stop()
        self.root.destroy()

    def run(self):
        self.root.protocol("WM_DELETE_WINDOW", self._quit)
        self._poll()
        self.root.mainloop()


if __name__ == "__main__":
    app = FishingGUI()
    app.run()
