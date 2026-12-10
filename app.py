import math
import os
import random
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import wave
import webbrowser

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageTk

WIDTH, HEIGHT = 1280, 720
FPS = 30
DURATION = 10.0
TOTAL_FRAMES = int(FPS * DURATION)


def resource_path(relative_path: str) -> str:
    base_path = getattr(sys, "_MEIPASS", os.path.abspath("."))
    return os.path.join(base_path, relative_path)


# =====================================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =====================================================================
def load_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = [
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/seguisb.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def smoothstep(t: float) -> float:
    t = clamp(t)
    return t * t * (3.0 - 2.0 * t)


def ease_out_cubic(t: float) -> float:
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 3


def ease_out_back(t: float) -> float:
    t = clamp(t)
    c1 = 1.70158
    c3 = c1 + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)


def create_background(bg_image_path: str | None) -> Image.Image:
    if bg_image_path and os.path.exists(bg_image_path):
        bg = Image.open(bg_image_path).convert("RGB").resize((WIDTH, HEIGHT))
        overlay = Image.new("RGBA", (WIDTH, HEIGHT), (6, 12, 22, 165))
        return Image.alpha_composite(bg.convert("RGBA"), overlay).convert("RGB")

    y, x = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
    r = np.full((HEIGHT, WIDTH), 7.0)
    g = np.full((HEIGHT, WIDTH), 13.0)
    b = np.full((HEIGHT, WIDTH), 24.0)

    glows = [
        (170, 260, 190, (25, 110, 230), 0.45),
        (170, 520, 160, (15, 160, 220), 0.30),
        (1130, 320, 230, (20, 100, 220), 0.40),
        (640, 360, 420, (15, 55, 95), 0.35),
    ]
    for gx, gy, rad, col, strength in glows:
        dist2 = ((x - gx) ** 2 + (y - gy) ** 2) / (rad**2)
        mask = np.exp(-dist2) * strength
        r += col[0] * mask
        g += col[1] * mask
        b += col[2] * mask

    img = np.stack(
        [np.clip(r, 0, 255), np.clip(g, 0, 255), np.clip(b, 0, 255)], axis=-1
    ).astype(np.uint8)
    pil_bg = Image.fromarray(img)

    draw = ImageDraw.Draw(pil_bg, "RGBA")
    for gx in range(80, WIDTH, 160):
        draw.line([(gx, 0), (gx, HEIGHT)], fill=(40, 140, 190, 18), width=1)
    for gy in range(80, HEIGHT, 160):
        draw.line([(0, gy), (WIDTH, gy)], fill=(40, 140, 190, 18), width=1)
    return pil_bg


# =====================================================================
# СИНТЕЗ ЗВУКОВЫХ ЭФФЕКТОВ (БЕЗ ОЗВУЧКИ)
# =====================================================================
def build_audio_track(wav_path: str, with_sound: bool) -> None:
    sr = 44100
    total_samples = int(sr * DURATION)
    mix = np.zeros(total_samples, dtype=np.float32)

    if with_sound:

        def add_tone(
            start_s: float, dur_s: float, freq_start: float, freq_end: float, amp: float
        ):
            i0 = int(start_s * sr)
            n = int(dur_s * sr)
            if i0 >= total_samples:
                return
            n = min(n, total_samples - i0)
            t = np.linspace(0, dur_s, n, endpoint=False)
            freqs = np.linspace(freq_start, freq_end, n)
            phase = 2.0 * np.pi * np.cumsum(freqs) / sr
            env = np.exp(-t * (6.0 / max(dur_s, 0.01))) * np.minimum(1.0, t / 0.005)
            mix[i0 : i0 + n] += amp * np.sin(phase) * env

        add_tone(1.60, 0.06, 950.0, 280.0, 0.35)

        tick_t = 1.75
        while tick_t < 7.15:
            progress = (tick_t - 1.75) / (7.15 - 1.75)
            pitch = 520.0 + 260.0 * (progress**2)
            add_tone(tick_t, 0.035, pitch, pitch * 0.75, 0.14)
            step = 0.055 + 0.24 * (progress**2.4)
            tick_t += step

        for freq, amp in [
            (110.0, 0.28),
            (440.0, 0.16),
            (554.37, 0.14),
            (659.25, 0.14),
            (880.0, 0.12),
        ]:
            add_tone(7.30, 2.2, freq, freq * 1.005, amp)

    mix = np.clip(mix, -0.98, 0.98)
    pcm = (mix * 32767.0).astype(np.int16)
    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


# =====================================================================
# ОТРИСОВКА КАДРОВ И СБОРКА ВИДЕО
# =====================================================================
def draw_chamfered_box(
    draw: ImageDraw.ImageDraw,
    rect,
    chamfer: int,
    fill=None,
    outline=None,
    width: int = 3,
):
    x1, y1, x2, y2 = rect
    c = chamfer
    pts = [
        (x1 + c, y1),
        (x2 - c, y1),
        (x2, y1 + c),
        (x2, y2 - c),
        (x2 - c, y2),
        (x1 + c, y2),
        (x1, y2 - c),
        (x1, y1 + c),
    ]
    draw.polygon(pts, fill=fill, outline=outline)
    if outline and width > 1:
        draw.line(pts + [pts[0]], fill=outline, width=width, joint="curve")


def draw_star(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r_outer: float,
    r_inner: float,
    color,
):
    pts = []
    for i in range(10):
        ang = -math.pi / 2 + i * math.pi / 5
        r = r_outer if i % 2 == 0 else r_inner
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    draw.polygon(pts, fill=color)


class RollVideoGenerator:
    def __init__(
        self, target_num: int, min_val: int, max_val: int, bg_path: str | None
    ):
        self.target = target_num
        self.min_val = min_val
        self.max_val = max_val
        self.bg = create_background(bg_path)

        self.font_title = load_font(34)
        self.font_label = load_font(22)
        self.font_btn = load_font(28)
        self.font_reel = load_font(64)
        self.font_winner = load_font(175)
        self.font_sub = load_font(30)

        self.rng = random.Random(target_num * 9973)

        self.reel_lengths = [26, 36, 30]
        self.stop_times = [5.85, 7.10, 6.25]
        self.reels = []
        for col in range(3):
            length = self.reel_lengths[col]
            strip = [
                self.rng.randint(self.min_val, self.max_val) for _ in range(length + 4)
            ]
            if col == 1:
                strip[length] = target_num
            self.reels.append(strip)

        self.click_particles = [
            (
                self.rng.uniform(0, 2 * math.pi),
                self.rng.uniform(70, 290),
                self.rng.uniform(2.0, 4.5),
            )
            for _ in range(75)
        ]
        self.win_particles = [
            (
                self.rng.uniform(0, 2 * math.pi),
                self.rng.uniform(60, 460),
                self.rng.uniform(4.0, 9.5),
                self.rng.choice([True, False]),
            )
            for _ in range(95)
        ]

    def render_frame(self, frame_idx: int) -> np.ndarray:
        t = frame_idx / FPS
        canvas = self.bg.copy().convert("RGBA")

        glow_layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        ui_layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        g_draw = ImageDraw.Draw(glow_layer, "RGBA")
        draw = ImageDraw.Draw(ui_layer, "RGBA")

        draw_chamfered_box(
            draw,
            (250, 35, 1030, 685),
            chamfer=26,
            fill=(10, 22, 36, 215),
            outline=(45, 185, 220, 140),
            width=2,
        )
        draw.text(
            (WIDTH // 2, 76),
            "ГЕНЕРАТОР СЛУЧАЙНЫХ ЧИСЕЛ",
            font=self.font_title,
            fill=(185, 245, 255, 255),
            anchor="mm",
        )

        draw.text(
            (435, 142),
            "МИН:",
            font=self.font_label,
            fill=(150, 215, 235, 255),
            anchor="rm",
        )
        draw.rectangle(
            (445, 124, 545, 160),
            fill=(14, 34, 52, 235),
            outline=(70, 210, 240, 200),
            width=2,
        )
        draw.text(
            (495, 142),
            str(self.min_val),
            font=self.font_label,
            fill=(240, 250, 255, 255),
            anchor="mm",
        )

        draw.text(
            (755, 142),
            "МАКС:",
            font=self.font_label,
            fill=(150, 215, 235, 255),
            anchor="rm",
        )
        draw.rectangle(
            (765, 124, 865, 160),
            fill=(14, 34, 52, 235),
            outline=(70, 210, 240, 200),
            width=2,
        )
        draw.text(
            (815, 142),
            str(self.max_val),
            font=self.font_label,
            fill=(240, 250, 255, 255),
            anchor="mm",
        )

        bx1, by1, bx2, by2 = 340, 195, 940, 545
        is_winner = t >= 7.30

        frame_color = (255, 210, 85, 255) if is_winner else (65, 220, 245, 235)
        draw_chamfered_box(
            draw,
            (bx1, by1, bx2, by2),
            chamfer=24,
            fill=(8, 20, 32, 245),
            outline=frame_color,
            width=4,
        )
        draw_chamfered_box(
            g_draw, (bx1, by1, bx2, by2), chamfer=24, outline=frame_color, width=10
        )

        grid_col = (190, 155, 65, 32) if is_winner else (55, 185, 215, 34)
        for gx in range(bx1 + 30, bx2, 30):
            draw.line([(gx, by1 + 14), (gx, by2 - 14)], fill=grid_col, width=1)
        for gy in range(by1 + 30, by2, 30):
            draw.line([(bx1 + 14, gy), (bx2 - 14, gy)], fill=grid_col, width=1)

        if 2.2 <= t < 7.3:
            pulse = 0.5 + 0.5 * math.sin((t - 2.2) * 10.0)
            amber_alpha = int(180 * smoothstep((t - 2.2) / 1.5))
            draw.line(
                [(bx1 + 24, by1), (bx1 + 140, by1)],
                fill=(255, 195, 65, amber_alpha),
                width=5,
            )
            draw.line(
                [(bx1, by1 + 24), (bx1, by2 - 24)],
                fill=(255, 195, 65, amber_alpha),
                width=5,
            )
            draw.line(
                [(bx1 + 24, by2), (bx1 + 140, by2)],
                fill=(255, 195, 65, amber_alpha),
                width=5,
            )

            cyan_a = int(170 + 85 * pulse)
            draw.line(
                [(bx2 - 140, by1), (bx2 - 24, by1)],
                fill=(80, 245, 255, cyan_a),
                width=5,
            )
            draw.line(
                [(bx2, by1 + 24), (bx2, by2 - 24)], fill=(80, 245, 255, cyan_a), width=5
            )
            draw.line(
                [(bx2 - 140, by2), (bx2 - 24, by2)],
                fill=(80, 245, 255, cyan_a),
                width=5,
            )

        cx_screen = (bx1 + bx2) // 2
        cy_screen = (by1 + by2) // 2

        if t < 1.65:
            draw.rectangle(
                (cx_screen - 82, cy_screen - 8, cx_screen - 14, cy_screen + 8),
                fill=(175, 245, 255, 255),
            )
            draw.rectangle(
                (cx_screen + 14, cy_screen - 8, cx_screen + 82, cy_screen + 8),
                fill=(175, 245, 255, 255),
            )
            g_draw.rectangle(
                (cx_screen - 82, cy_screen - 8, cx_screen - 14, cy_screen + 8),
                fill=(70, 230, 255, 180),
            )
            g_draw.rectangle(
                (cx_screen + 14, cy_screen - 8, cx_screen + 82, cy_screen + 8),
                fill=(70, 230, 255, 180),
            )
        else:
            reel_img = Image.new("RGBA", (bx2 - bx1 - 24, by2 - by1 - 24), (0, 0, 0, 0))
            r_draw = ImageDraw.Draw(reel_img, "RGBA")
            rw, rh = reel_img.size

            fade_bg_alpha = 1.0 if not is_winner else max(0.14, 1.0 - (t - 7.30) / 0.45)
            col_xs = [rw * 0.20, rw * 0.50, rw * 0.80]
            row_spacing = 104.0

            for col in range(3):
                stop_t = self.stop_times[col]
                spin_prog = ease_out_cubic((t - 1.65) / (stop_t - 1.65))
                pos = spin_prog * self.reel_lengths[col]
                base_idx = int(math.floor(pos))
                frac = pos - base_idx

                for row_offset in (-2, -1, 0, 1, 2):
                    idx = clamp(base_idx + row_offset, 0, len(self.reels[col]) - 1)
                    val = self.reels[col][int(idx)]
                    y_pos = (rh / 2.0) + (row_offset - frac) * row_spacing

                    is_landed_target = (
                        col == 1 and int(idx) == self.reel_lengths[1] and t >= 6.95
                    )
                    if is_landed_target:
                        num_col = (255, 215, 75, int(255 * fade_bg_alpha))
                    else:
                        num_col = (210, 240, 245, int(235 * fade_bg_alpha))

                    r_draw.text(
                        (col_xs[col], y_pos),
                        f"{val:02d}",
                        font=self.font_reel,
                        fill=num_col,
                        anchor="mm",
                    )

            ui_layer.alpha_composite(reel_img, (bx1 + 12, by1 + 12))

        btn_scale = 0.94 if 1.55 <= t <= 1.72 else 1.0
        bw, bh = int(310 * btn_scale), int(62 * btn_scale)
        btn_rect = (
            WIDTH // 2 - bw // 2,
            616 - bh // 2,
            WIDTH // 2 + bw // 2,
            616 + bh // 2,
        )
        draw.rounded_rectangle(
            btn_rect,
            radius=10,
            fill=(65, 225, 245, 255),
            outline=(190, 250, 255, 255),
            width=2,
        )
        g_draw.rounded_rectangle(btn_rect, radius=10, fill=(45, 215, 245, 140))
        draw.text(
            (WIDTH // 2, 616),
            "ГЕНЕРИРОВАТЬ",
            font=self.font_btn,
            fill=(8, 24, 38, 255),
            anchor="mm",
        )

        if 1.60 <= t <= 3.0:
            dt = t - 1.60
            alpha = int(255 * max(0.0, 1.0 - dt / 1.4))
            for ang, spd, size in self.click_particles:
                px = WIDTH // 2 + math.cos(ang) * spd * (dt**0.75)
                py = 616 + math.sin(ang) * spd * (dt**0.75)
                draw.ellipse(
                    (px - size, py - size, px + size, py + size),
                    fill=(110, 245, 255, alpha),
                )
                g_draw.ellipse(
                    (
                        px - size * 1.8,
                        py - size * 1.8,
                        px + size * 1.8,
                        py + size * 1.8,
                    ),
                    fill=(60, 220, 255, alpha // 2),
                )

        if 0.25 <= t <= 2.65:
            move_p = smoothstep((t - 0.25) / 0.85)
            cx_cur = int(840 + (655 - 840) * move_p)
            cy_cur = int(735 + (622 - 735) * move_p)
            cur_alpha = int(255 * (1.0 - smoothstep((t - 2.15) / 0.50)))
            cursor_poly = [
                (cx_cur, cy_cur),
                (cx_cur, cy_cur + 34),
                (cx_cur + 9, cy_cur + 26),
                (cx_cur + 16, cy_cur + 39),
                (cx_cur + 21, cy_cur + 36),
                (cx_cur + 14, cy_cur + 23),
                (cx_cur + 25, cy_cur + 23),
            ]
            draw.polygon(
                cursor_poly,
                fill=(255, 255, 255, cur_alpha),
                outline=(15, 25, 35, cur_alpha),
            )

        if is_winner:
            dt = t - 7.30
            pop = ease_out_back(min(1.0, dt / 0.35))

            for ang, spd, size, is_star in self.win_particles:
                dist = spd * (dt**0.65)
                px = cx_screen + math.cos(ang) * dist
                py = cy_screen - 12 + math.sin(ang) * dist * 0.72
                p_alpha = int(245 * min(1.0, dt / 0.15))
                col = (255, 225, 115, p_alpha)
                if is_star:
                    draw_star(draw, px, py, size * 1.4, size * 0.55, col)
                else:
                    draw.ellipse(
                        (
                            px - size * 0.6,
                            py - size * 0.6,
                            px + size * 0.6,
                            py + size * 0.6,
                        ),
                        fill=col,
                    )

            win_str = str(self.target)
            font_scaled = load_font(max(24, int(175 * pop)))
            draw.text(
                (cx_screen, cy_screen - 14),
                win_str,
                font=font_scaled,
                fill=(145, 95, 15, 240),
                anchor="mm",
            )
            draw.text(
                (cx_screen, cy_screen - 18),
                win_str,
                font=font_scaled,
                fill=(255, 215, 95, 255),
                anchor="mm",
            )
            g_draw.text(
                (cx_screen, cy_screen - 18),
                win_str,
                font=font_scaled,
                fill=(255, 195, 55, 190),
                anchor="mm",
            )

            if dt < 0.55:
                flare_a = int(255 * (1.0 - dt / 0.55))
                fr = int(140 * (1.0 - dt / 0.6))
                g_draw.ellipse(
                    (
                        cx_screen - fr,
                        cy_screen - 18 - fr,
                        cx_screen + fr,
                        cy_screen - 18 + fr,
                    ),
                    fill=(255, 250, 220, flare_a),
                )

            sub_a = int(255 * smoothstep(dt / 0.25))
            draw.text(
                (cx_screen, cy_screen + 115),
                f"ВЫПАВШЕЕ ЧИСЛО: {self.target}",
                font=self.font_sub,
                fill=(255, 248, 225, sub_a),
                anchor="mm",
            )

        glow_blurred = glow_layer.filter(ImageFilter.GaussianBlur(radius=9))
        canvas = Image.alpha_composite(canvas, glow_blurred)
        canvas = Image.alpha_composite(canvas, ui_layer)

        zoom = 1.0 + 0.28 * smoothstep((t - 3.0) / 4.3)
        if zoom > 1.001:
            crop_w = WIDTH / zoom
            crop_h = HEIGHT / zoom
            focus_x, focus_y = 640.0, 382.0
            x0 = clamp(focus_x - crop_w / 2.0, 0.0, WIDTH - crop_w)
            y0 = clamp(focus_y - crop_h / 2.0, 0.0, HEIGHT - crop_h)
            canvas = canvas.crop((x0, y0, x0 + crop_w, y0 + crop_h)).resize(
                (WIDTH, HEIGHT), Image.Resampling.BILINEAR
            )

        return np.asarray(canvas.convert("RGB"), dtype=np.uint8)


def generate_video_for_number(
    target_num: int,
    min_val: int,
    max_val: int,
    bg_path: str | None,
    with_sound: bool,
    out_path: str,
    ffmpeg_exe: str,
    progress_cb=None,
) -> None:
    renderer = RollVideoGenerator(target_num, min_val, max_val, bg_path)
    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

    with tempfile.TemporaryDirectory() as tmpdir:
        wav_path = os.path.join(tmpdir, "sound.wav")
        build_audio_track(wav_path, with_sound=with_sound)

        cmd = [
            ffmpeg_exe,
            "-y",
            "-f",
            "rawvideo",
            "-vcodec",
            "rawvideo",
            "-s",
            f"{WIDTH}x{HEIGHT}",
            "-pix_fmt",
            "rgb24",
            "-r",
            str(FPS),
            "-i",
            "-",
            "-i",
            wav_path,
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            out_path,
        ]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creation_flags,
        )
        for frame_idx in range(TOTAL_FRAMES):
            frame = renderer.render_frame(frame_idx)
            proc.stdin.write(frame.tobytes())
            if progress_cb and frame_idx % 5 == 0:
                progress_cb(frame_idx + 1, TOTAL_FRAMES)
        proc.stdin.close()
        proc.wait()


# =====================================================================
# РАБОЧАЯ ПАНЕЛЬ НАСТРОЕК С ВКЛАДКАМИ (TKINTER GUI)
# =====================================================================
class RollGeneratorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Генератор роликов с числами")
        self.root.geometry("540x430")
        self.root.resizable(False, False)

        ico_file = resource_path("icon.ico")
        if os.path.exists(ico_file):
            try:
                self.root.iconbitmap(ico_file)
            except Exception:
                pass

        self.numbers_var = tk.StringVar(value="78, 14, 316")
        self.min_var = tk.StringVar(value="1")
        self.max_var = tk.StringVar(value="316")
        self.out_dir_var = tk.StringVar(value=os.path.abspath("output_videos"))
        self.bg_path_var = tk.StringVar(value="")
        self.sound_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Готов к работе")
        self.about_icon_img = None

        self._build_ui()

    def _build_ui(self):
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill="both", expand=True, padx=8, pady=8)

        tab_gen = ttk.Frame(notebook, padding=8)
        tab_about = ttk.Frame(notebook, padding=14)

        notebook.add(tab_gen, text="Генератор")
        notebook.add(tab_about, text="О разработчике")

        self._build_generator_tab(tab_gen)
        self._build_about_tab(tab_about)

    def _build_generator_tab(self, parent: ttk.Frame):
        pad = {"padx": 8, "pady": 5}

        ttk.Label(parent, text="Числа (через запятую или пробел):").grid(
            row=0, column=0, columnspan=3, sticky="w", **pad
        )
        ttk.Entry(parent, textvariable=self.numbers_var, width=58).grid(
            row=1, column=0, columnspan=3, sticky="we", padx=8
        )

        range_frame = ttk.Frame(parent)
        range_frame.grid(row=2, column=0, columnspan=3, sticky="w", **pad)
        ttk.Label(range_frame, text="МИН:").pack(side="left")
        ttk.Entry(range_frame, textvariable=self.min_var, width=10).pack(
            side="left", padx=(6, 24)
        )
        ttk.Label(range_frame, text="МАКС:").pack(side="left")
        ttk.Entry(range_frame, textvariable=self.max_var, width=10).pack(
            side="left", padx=(6, 0)
        )

        ttk.Label(parent, text="Папка для сохранения:").grid(
            row=3, column=0, columnspan=3, sticky="w", padx=8, pady=(6, 2)
        )
        ttk.Entry(parent, textvariable=self.out_dir_var, width=44).grid(
            row=4, column=0, columnspan=2, sticky="we", padx=(8, 4)
        )
        ttk.Button(parent, text="Обзор...", command=self._choose_out_dir).grid(
            row=4, column=2, sticky="e", padx=(0, 8)
        )

        ttk.Label(parent, text="Фоновая картинка (необязательно):").grid(
            row=5, column=0, columnspan=3, sticky="w", padx=8, pady=(6, 2)
        )
        ttk.Entry(parent, textvariable=self.bg_path_var, width=36).grid(
            row=6, column=0, sticky="we", padx=(8, 4)
        )
        ttk.Button(parent, text="Выбрать...", command=self._choose_bg).grid(
            row=6, column=1, padx=2
        )
        ttk.Button(parent, text="Сброс", command=lambda: self.bg_path_var.set("")).grid(
            row=6, column=2, padx=(2, 8)
        )

        ttk.Checkbutton(
            parent,
            text="Включить звуковые эффекты (клик, барабаны, финал)",
            variable=self.sound_var,
        ).grid(row=7, column=0, columnspan=3, sticky="w", **pad)

        self.start_btn = ttk.Button(
            parent, text="Сгенерировать ролики", command=self._on_start
        )
        self.start_btn.grid(
            row=8, column=0, columnspan=3, sticky="we", padx=8, pady=(8, 6)
        )

        self.progress = ttk.Progressbar(parent, mode="determinate", maximum=100)
        self.progress.grid(row=9, column=0, columnspan=3, sticky="we", padx=8, pady=4)

        ttk.Label(parent, textvariable=self.status_var, foreground="#333").grid(
            row=10, column=0, columnspan=3, sticky="w", padx=8
        )

    def _build_about_tab(self, parent: ttk.Frame):
        # Миниатюра логотипа программы, если рядом есть icon.ico или icon.jpg
        for icon_name in ("icon.ico", "icon.jpg", "icon.png"):
            icon_path = resource_path(icon_name)
            if os.path.exists(icon_path):
                try:
                    pil_icon = (
                        Image.open(icon_path)
                        .convert("RGBA")
                        .resize((72, 72), Image.Resampling.LANCZOS)
                    )
                    self.about_icon_img = ImageTk.PhotoImage(pil_icon)
                    ttk.Label(parent, image=self.about_icon_img).pack(pady=(2, 8))
                    break
                except Exception:
                    pass

        dedication = "Связь с разработчиком:"
        ttk.Label(
            parent,
            text=dedication,
            font=("Segoe UI", 10, "bold"),
            justify="center",
            wraplength=460,
        ).pack(pady=(4, 16))

        ttk.Separator(parent, orient="horizontal").pack(fill="x", padx=20, pady=6)

        contacts_frame = ttk.Frame(parent)
        contacts_frame.pack(pady=10)

        # Telegram
        ttk.Label(contacts_frame, text="Telegram:", font=("Segoe UI", 10)).grid(
            row=0, column=0, sticky="e", padx=6, pady=6
        )
        tg_link = tk.Label(
            contacts_frame,
            text="@runtime_err",
            font=("Segoe UI", 10, "underline"),
            fg="#0066CC",
            cursor="hand2",
        )
        tg_link.grid(row=0, column=1, sticky="w", padx=4)
        tg_link.bind(
            "<Button-1>", lambda e: webbrowser.open("https://t.me/runtime_err")
        )

        tg_copy_btn = ttk.Button(contacts_frame, text="Копировать", width=13)
        tg_copy_btn.config(
            command=lambda b=tg_copy_btn: self._copy_to_clipboard("@runtime_err", b)
        )
        tg_copy_btn.grid(row=0, column=2, padx=(12, 0))

        # Email
        ttk.Label(contacts_frame, text="Почта:", font=("Segoe UI", 10)).grid(
            row=1, column=0, sticky="e", padx=6, pady=6
        )
        mail_link = tk.Label(
            contacts_frame,
            text="by_maks@internet.ru",
            font=("Segoe UI", 10, "underline"),
            fg="#0066CC",
            cursor="hand2",
        )
        mail_link.grid(row=1, column=1, sticky="w", padx=4)
        mail_link.bind(
            "<Button-1>", lambda e: webbrowser.open("mailto:by_maks@internet.ru")
        )

        mail_copy_btn = ttk.Button(contacts_frame, text="Копировать", width=13)
        mail_copy_btn.config(
            command=lambda b=mail_copy_btn: self._copy_to_clipboard(
                "by_maks@internet.ru", b
            )
        )
        mail_copy_btn.grid(row=1, column=2, padx=(12, 0))

        ttk.Label(
            parent,
            text="Генератор роликов • Версия 1.0 (2026)",
            font=("Segoe UI", 8),
            foreground="#666666",
        ).pack(side="bottom", pady=(8, 0))

    def _copy_to_clipboard(self, text: str, button: ttk.Button):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        button.config(text="Скопировано!")
        self.root.after(1500, lambda: button.config(text="Копировать"))

    def _choose_out_dir(self):
        folder = filedialog.askdirectory(initialdir=self.out_dir_var.get())
        if folder:
            self.out_dir_var.set(folder)

    def _choose_bg(self):
        path = filedialog.askopenfilename(
            filetypes=[
                ("Изображения", "*.png *.jpg *.jpeg *.webp *.bmp"),
                ("Все файлы", "*.*"),
            ]
        )
        if path:
            self.bg_path_var.set(path)

    def _on_start(self):
        try:
            min_val = int(self.min_var.get().strip())
            max_val = int(self.max_var.get().strip())
            if min_val >= max_val:
                raise ValueError("МИН должен быть меньше МАКС.")

            raw_nums = self.numbers_var.get().replace(",", " ").split()
            numbers = [int(x) for x in raw_nums]
            if not numbers:
                raise ValueError("Укажите хотя бы одно число.")

            for n in numbers:
                if not (min_val <= n <= max_val):
                    raise ValueError(
                        f"Число {n} выходит за пределы [{min_val}, {max_val}]."
                    )
        except ValueError as e:
            messagebox.showerror("Ошибка ввода", str(e))
            return

        out_dir = self.out_dir_var.get().strip()
        if not out_dir:
            messagebox.showerror("Ошибка", "Укажите папку для сохранения.")
            return

        bg_path = self.bg_path_var.get().strip() or None
        with_sound = self.sound_var.get()

        self.start_btn.config(state="disabled")
        self.progress["value"] = 0

        thread = threading.Thread(
            target=self._run_batch,
            args=(numbers, min_val, max_val, bg_path, with_sound, out_dir),
            daemon=True,
        )
        thread.start()

    def _run_batch(self, numbers, min_val, max_val, bg_path, with_sound, out_dir):
        try:
            os.makedirs(out_dir, exist_ok=True)
            ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
            total_videos = len(numbers)

            for idx, num in enumerate(numbers):
                out_file = os.path.join(out_dir, f"roll_{num}.mp4")

                def on_frame(cur_f, tot_f, v_idx=idx, n=num):
                    overall = ((v_idx + cur_f / tot_f) / total_videos) * 100.0
                    self.root.after(
                        0,
                        lambda p=overall, vi=v_idx + 1, num_val=n: (
                            self.progress.configure(value=p),
                            self.status_var.set(
                                f"Ролик {vi}/{total_videos}: число {num_val} ({int(p)}%)..."
                            ),
                        ),
                    )

                generate_video_for_number(
                    num,
                    min_val,
                    max_val,
                    bg_path,
                    with_sound,
                    out_file,
                    ffmpeg_exe,
                    on_frame,
                )

            self.root.after(
                0,
                lambda: (
                    self.progress.configure(value=100),
                    self.status_var.set("Готово! Все ролики созданы."),
                    self.start_btn.configure(state="normal"),
                    messagebox.showinfo(
                        "Готово", f"Создано роликов: {total_videos}\nПапка: {out_dir}"
                    ),
                ),
            )
        except Exception as exc:
            self.root.after(
                0,
                lambda err=str(exc): (
                    self.status_var.set("Ошибка при генерации"),
                    self.start_btn.configure(state="normal"),
                    messagebox.showerror("Ошибка", err),
                ),
            )


if __name__ == "__main__":
    root = tk.Tk()
    app = RollGeneratorApp(root)
    root.mainloop()
