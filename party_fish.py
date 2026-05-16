"""
Party Animals 自动钓鱼工具 v2
带校准功能 - 先点击鱼饵位置和仪表盘位置
按 F1 启动/停止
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
from pynput.keyboard import Key, Listener as KeyboardListener
import tkinter as tk
from tkinter import ttk

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")

DEFAULT_CONFIG = {
    "bait_x": 1770, "bait_y": 970, "bait_w": 55, "bait_h": 50,
    "gauge_cx": 960, "gauge_cy": 935, "gauge_w": 310, "gauge_h": 65,
    "catch_cx": 960, "catch_cy": 80, "catch_w": 300, "catch_h": 100,
    "bait_threshold": 0.04,
    "needle_right_threshold": 8,
    "needle_left_threshold": -5,
    "click_interval": 0.05,
    "reel_loop_interval": 0.04,
    "catch_wait": 1.5,
    "cast_hold_time": 1.0,
    "cast_wait_after": 0.5,
}

def load_config():
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        for k, v in DEFAULT_CONFIG.items():
            if k not in cfg:
                cfg[k] = v
        return cfg
    return DEFAULT_CONFIG.copy()

def save_config(cfg):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


def find_game_window():
    """找到游戏窗口位置"""
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, '猛兽派对')
    if not hwnd:
        return None
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return {"left": rect.left, "top": rect.top,
            "right": rect.right, "bottom": rect.bottom,
            "width": rect.right - rect.left, "height": rect.bottom - rect.top}


class ScreenCapture:
    def __init__(self):
        self.sct = mss.MSS()

    def grab(self, left, top, width, height):
        region = {"left": left, "top": top, "width": width, "height": height}
        img = self.sct.grab(region)
        return np.array(img)[:, :, :3]

    def grab_point(self, cx, cy, w, h):
        return self.grab(cx - w // 2, cy - h // 2, w, h)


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


class FishingBot:
    def __init__(self, config, on_status=None):
        self.config = config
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
        self.on_status("已启动 - 等待咬钩")

    def stop(self):
        self.enabled = False
        self.running = False
        self.mouse.release_all()
        self.state = "IDLE"
        self.hold_active = False
        self.on_status("已停止")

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
        # 首次启动或手动状态，直接进入抛竿
        self.state = "CASTING"
        self._cast_start_time = time.time()
        self.mouse.hold_start()
        self.hold_active = True
        self.on_status(f"蓄力抛竿中... (已钓 {self.caught_count} 条)")

    def _tick_casting(self):
        # 长按蓄力，达到时间后释放抛竿
        elapsed = time.time() - self._cast_start_time
        if elapsed >= self.config["cast_hold_time"]:
            self.mouse.hold_stop()
            self.hold_active = False
            self.state = "WAITING"
            self.bait.reset()
            self.catch.reset()
            self.on_status(f"等待咬钩... (已钓 {self.caught_count} 条)")

    def _tick_waiting(self):
        # 等待鱼饵数量变化 = 鱼咬钩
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
        self.on_status(f"钓到鱼! (共 {self.caught_count} 条)")

    def _tick_caught(self):
        time.sleep(self.config["catch_wait"])
        self.mouse.click(0.1)
        time.sleep(self.config["cast_wait_after"])
        # 进入抛竿状态
        self.state = "CASTING"
        self._cast_start_time = time.time()
        self.mouse.hold_start()
        self.hold_active = True
        self.on_status(f"蓄力抛竿中... (已钓 {self.caught_count} 条)")
        self.on_status(f"等待咬钩... (已钓 {self.caught_count} 条)")


# ============================================================
# 校准窗口
# ============================================================
class CalibrateWindow:
    """让用户点击截屏来选择鱼饵和仪表盘位置"""

    def __init__(self, root, on_done):
        self.on_done = on_done
        self.capture = ScreenCapture()
        self.step = 0  # 0=鱼饵, 1=仪表盘, 2=完成

        self.win = tk.Toplevel(root)
        self.win.title("校准 - 点击截图中的位置")
        self.win.geometry("1280x720")
        self.win.attributes("-topmost", True)

        self.label = tk.Label(self.win, text="步骤1: 请在截图上点击【鱼饵数量数字】的位置",
                              font=("Microsoft YaHei", 12), fg="blue")
        self.label.pack(pady=5)

        self.canvas = tk.Canvas(self.win, width=1280, height=720)
        self.canvas.pack()
        self.canvas.bind("<Button-1>", self._on_click)

        self._load_screenshot()

    def _load_screenshot(self):
        import tkinter.messagebox as mb
        full = self.capture.grab(0, 0, 1920, 1080)
        # 缩放到 1280x720 显示
        small = cv2.resize(full, (1280, 720))
        # 转换为 tkinter 可用格式
        from PIL import Image, ImageTk
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        self.photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        self.scale_x = 1920 / 1280
        self.scale_y = 1080 / 720

    def _on_click(self, event):
        real_x = int(event.x * self.scale_x)
        real_y = int(event.y * self.scale_y)

        if self.step == 0:
            self.bait_pos = (real_x, real_y)
            self.step = 1
            self.label.config(text="步骤2: 请在截图上点击【仪表盘中心】的位置")
            # 画标记
            canvas_x = event.x
            canvas_y = event.y
            self.canvas.create_oval(canvas_x - 10, canvas_y - 10, canvas_x + 10, canvas_y + 10,
                                    outline="red", width=2)
            self.canvas.create_text(canvas_x + 15, canvas_y, text="鱼饵", fill="red",
                                    font=("Microsoft YaHei", 10))
        elif self.step == 1:
            self.gauge_pos = (real_x, real_y)
            self.step = 2
            canvas_x = event.x
            canvas_y = event.y
            self.canvas.create_oval(canvas_x - 10, canvas_y - 10, canvas_x + 10, canvas_y + 10,
                                    outline="lime", width=2)
            self.canvas.create_text(canvas_x + 15, canvas_y, text="仪表盘", fill="lime",
                                    font=("Microsoft YaHei", 10))
            self.label.config(text="校准完成! 点击任意处关闭")
            self.label.config(fg="green")
        elif self.step == 2:
            self.on_done(self.bait_pos, self.gauge_pos)
            self.win.destroy()


# ============================================================
# 调试窗口 - 实时显示检测区域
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
            c = self.bot.capture
            b = self.bot.bait
            g = self.bot.gauge

            # 截取鱼饵区域
            bait_img = c.grab_point(b.cx, b.cy, b.w, b.h)
            # 截取仪表盘
            gauge_img = c.grab_point(g.cx, g.cy, g.w, g.h)

            from PIL import Image, ImageTk

            # 鱼饵放大显示
            bait_big = cv2.resize(bait_img, (200, 180), interpolation=cv2.INTER_NEAREST)
            bait_rgb = cv2.cvtColor(bait_big, cv2.COLOR_BGR2RGB)
            bait_photo = ImageTk.PhotoImage(Image.fromarray(bait_rgb))
            self.canvas.create_image(10, 10, anchor="nw", image=bait_photo)
            self._bait_photo = bait_photo
            self.canvas.create_text(110, 200, text="鱼饵区域", font=("Microsoft YaHei", 10))

            # 仪表盘放大显示
            gauge_big = cv2.resize(gauge_img, (600, 230), interpolation=cv2.INTER_NEAREST)
            gauge_rgb = cv2.cvtColor(gauge_big, cv2.COLOR_BGR2RGB)
            gauge_photo = ImageTk.PhotoImage(Image.fromarray(gauge_rgb))
            self.canvas.create_image(10, 230, anchor="nw", image=gauge_photo)
            self._gauge_photo = gauge_photo
            self.canvas.create_text(310, 470, text="仪表盘区域", font=("Microsoft YaHei", 10))

            # 显示状态信息
            info = f"状态: {self.bot.state} | 指针历史: {g.history[-3:] if g.history else '无'} | 运动: {g.get_movement()}"
            self.canvas.create_text(350, 490, text=info, font=("Microsoft YaHei", 9), fill="yellow")

            self.win.after(200, self._update)
        except Exception as e:
            self.canvas.create_text(350, 250, text=f"错误: {e}", fill="red")
            self.win.after(1000, self._update)


# ============================================================
# 主 GUI
# ============================================================
class FishingGUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Party Animals 自动钓鱼 v2")
        self.root.geometry("380x480")
        self.root.resizable(False, False)
        self.root.attributes("-topmost", True)

        self.config = load_config()
        self.bot = FishingBot(self.config, on_status=self._update_status)
        self._status_text = "就绪"

        self._setup_ui()
        self._setup_hotkey()

    def _setup_ui(self):
        title = tk.Label(self.root, text="Party Animals 自动钓鱼",
                         font=("Microsoft YaHei", 14, "bold"))
        title.pack(pady=(10, 5))

        # 状态
        sf = tk.LabelFrame(self.root, text="状态", padx=10, pady=5)
        sf.pack(fill="x", padx=10, pady=5)
        self.status_label = tk.Label(sf, text="就绪 - 先校准再启动",
                                     font=("Microsoft YaHei", 10), fg="gray")
        self.status_label.pack(anchor="w")
        self.count_label = tk.Label(sf, text="钓到: 0 条", font=("Microsoft YaHei", 10))
        self.count_label.pack(anchor="w")

        # 按钮
        bf = tk.Frame(self.root)
        bf.pack(fill="x", padx=10, pady=5)

        self.cal_btn = tk.Button(bf, text="校准位置", font=("Microsoft YaHei", 10),
                                 bg="#2196F3", fg="white", width=10,
                                 command=self._calibrate)
        self.cal_btn.pack(side="left", padx=3)

        self.debug_btn = tk.Button(bf, text="调试视图", font=("Microsoft YaHei", 10),
                                   bg="#FF9800", fg="white", width=10,
                                   command=self._open_debug)
        self.debug_btn.pack(side="left", padx=3)

        self.toggle_btn = tk.Button(bf, text="启动 (F1)", font=("Microsoft YaHei", 10, "bold"),
                                    bg="#4CAF50", fg="white", width=10,
                                    command=self.bot.toggle)
        self.toggle_btn.pack(side="left", padx=3)

        # 设置
        sf2 = tk.LabelFrame(self.root, text="设置", padx=10, pady=5)
        sf2.pack(fill="x", padx=10, pady=5)

        tk.Label(sf2, text="收线灵敏度:").grid(row=0, column=0, sticky="w")
        self.sens_var = tk.IntVar(value=self.config["needle_right_threshold"])
        tk.Scale(sf2, from_=3, to=25, orient="horizontal", variable=self.sens_var,
                 length=150, command=self._on_sens).grid(row=0, column=1, padx=5)

        tk.Label(sf2, text="点击间隔(ms):").grid(row=1, column=0, sticky="w")
        self.intv_var = tk.IntVar(value=int(self.config["click_interval"] * 1000))
        tk.Scale(sf2, from_=20, to=200, orient="horizontal", variable=self.intv_var,
                 length=150, command=self._on_intv).grid(row=1, column=1, padx=5)

        tk.Label(sf2, text="检测频率(ms):").grid(row=2, column=0, sticky="w")
        self.freq_var = tk.IntVar(value=int(self.config["reel_loop_interval"] * 1000))
        tk.Scale(sf2, from_=20, to=100, orient="horizontal", variable=self.freq_var,
                 length=150, command=self._on_freq).grid(row=2, column=1, padx=5)

        tk.Label(sf2, text="蓄力时间(s):").grid(row=3, column=0, sticky="w")
        self.cast_var = tk.IntVar(value=int(self.config["cast_hold_time"] * 10))
        tk.Scale(sf2, from_=3, to=30, orient="horizontal", variable=self.cast_var,
                 length=150, command=self._on_cast).grid(row=3, column=1, padx=5)

        # 坐标显示
        sf3 = tk.LabelFrame(self.root, text="检测区域 (可通过校准调整)", padx=10, pady=5)
        sf3.pack(fill="x", padx=10, pady=5)
        self.coord_label = tk.Label(sf3, text=self._coord_text(), font=("Consolas", 9))
        self.coord_label.pack(anchor="w")

        hint = tk.Label(self.root, text="F1=启停 | 先点[校准位置]再启动",
                        font=("Microsoft YaHei", 8), fg="gray")
        hint.pack(pady=(5, 10))

        self._poll()

    def _coord_text(self):
        c = self.config
        return (f"鱼饵: ({c['bait_x']},{c['bait_y']})  "
                f"仪表盘: ({c['gauge_cx']},{c['gauge_cy']})")

    def _calibrate(self):
        self.bot.stop()
        CalibrateWindow(self.root, self._on_cal_done)

    def _on_cal_done(self, bait_pos, gauge_pos):
        self.config["bait_x"] = bait_pos[0]
        self.config["bait_y"] = bait_pos[1]
        self.config["gauge_cx"] = gauge_pos[0]
        self.config["gauge_cy"] = gauge_pos[1]
        self.bot.set_config(self.config)
        save_config(self.config)
        self.coord_label.config(text=self._coord_text())
        self._status_text = f"校准完成! 鱼饵({bait_pos[0]},{bait_pos[1]}) 仪表盘({gauge_pos[0]},{gauge_pos[1]})"

    def _open_debug(self):
        DebugWindow(self.root, self.bot)

    def _on_sens(self, v):
        self.config["needle_right_threshold"] = int(v)
        self.config["needle_left_threshold"] = -int(int(v) * 0.6)
        self.bot.set_config(self.config)
        save_config(self.config)

    def _on_intv(self, v):
        self.config["click_interval"] = int(v) / 1000.0
        self.bot.set_config(self.config)
        save_config(self.config)

    def _on_freq(self, v):
        self.config["reel_loop_interval"] = int(v) / 1000.0
        self.bot.set_config(self.config)
        save_config(self.config)

    def _on_cast(self, v):
        self.config["cast_hold_time"] = int(v) / 10.0
        self.bot.set_config(self.config)
        save_config(self.config)

    def _update_status(self, text):
        self._status_text = text

    def _poll(self):
        text = self._status_text
        if text:
            self.status_label.config(text=text)
        self.count_label.config(text=f"钓到: {self.bot.caught_count} 条")
        if self.bot.enabled:
            self.toggle_btn.config(text="停止 (F1)", bg="#f44336")
        else:
            self.toggle_btn.config(text="启动 (F1)", bg="#4CAF50")
        self.root.after(100, self._poll)

    def _setup_hotkey(self):
        def on_press(key):
            if key == Key.f1:
                self.root.after(0, self.bot.toggle)
        self._kb = KeyboardListener(on_press=on_press)
        self._kb.daemon = True
        self._kb.start()

    def _quit(self):
        self.bot.stop()
        self.root.destroy()

    def run(self):
        self.root.protocol("WM_DELETE_WINDOW", self._quit)
        self.root.mainloop()


if __name__ == "__main__":
    app = FishingGUI()
    app.run()
