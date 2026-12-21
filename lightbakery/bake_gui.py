# -*- coding: utf-8 -*-
"""B101 灯光烘焙工具 —— 选一个 .show.gz，自动生成带灯光动画的 .blend。

界面基于 tkinter（Python 自带），烘焙交给 Blender 后台跑。
"""

import glob
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, "settings.json")
BLENDER_SCRIPT = os.path.join(HERE, "blender_bake.py")

DEFAULT_MODEL = ""   # 在界面上点「选择 .blend」挑一版建模
DEFAULT_OUTDIR = os.path.join(os.path.expanduser("~"), "Desktop")
if not os.path.isdir(DEFAULT_OUTDIR):
    DEFAULT_OUTDIR = os.path.expanduser("~")

# 坏灯处理：现场 26-28 / 39-41 的绿灯珠坏了，暖白会偏玫红
FIX_LABELS = {
    "revert": "还原补偿（按健康灯预览）",
    "simulate": "模拟坏灯（按现场预览）",
    "none": "不处理（照 cue 原值）",
}


def find_blender():
    cands = []
    w = shutil.which("blender")
    if w:
        cands.append(w)
    cands.append(r"D:\Steam\steamapps\common\Blender\blender.exe")
    cands.append(r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe")
    cands.append(r"C:\Program Files\Steam\steamapps\common\Blender\blender.exe")
    for pat in (r"C:\Program Files\Blender Foundation\Blender*\blender.exe",
                r"D:\Program Files\Blender Foundation\Blender*\blender.exe"):
        cands += sorted(glob.glob(pat), reverse=True)
    for c in cands:
        if os.path.exists(c):
            return c
    return ""


class App(object):
    def __init__(self, root):
        self.root = root
        root.title("B101 灯光烘焙工具")
        root.geometry("920x790")
        root.minsize(860, 700)

        style = ttk.Style()
        try:
            style.theme_use("vista")
        except Exception:
            pass
        base = ("Microsoft YaHei UI", 10)
        root.option_add("*Font", base)
        style.configure(".", font=base)
        style.configure("TButton", padding=(10, 3))
        style.configure("TLabel", padding=(0, 0))
        style.configure("Head.TLabel", font=("Microsoft YaHei UI", 13, "bold"))
        style.configure("Sub.TLabel", foreground="#666")
        style.configure("Run.TButton", font=("Microsoft YaHei UI", 11, "bold"), padding=(18, 6))

        self.q = queue.Queue()
        self.busy = False
        self.last_out = ""

        st = self.load_settings()

        head = ttk.Frame(root, padding=(14, 12, 14, 0))
        head.pack(fill="x")
        ttk.Label(head, text="灯光烘焙工具", style="Head.TLabel").pack(anchor="w")
        ttk.Label(head, text="选一个 .show.gz + 基础建模，自动生成带灯光动画（和可选大屏 MV）的 .blend",
                  style="Sub.TLabel").pack(anchor="w", pady=(2, 0))

        frm = ttk.Frame(root, padding=(14, 10, 14, 12))
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)
        frm.columnconfigure(2, weight=0, minsize=160)

        self.var_show = tk.StringVar(value=st.get("show", ""))
        self.var_xml = tk.StringVar(value=st.get("xml", ""))
        self.var_model = tk.StringVar(value=st.get("model", DEFAULT_MODEL))
        self.var_mv = tk.StringVar(value=st.get("mv", ""))
        self.var_audio = tk.StringVar(value=st.get("audio", ""))
        self.var_face_w = tk.StringVar(value=str(st.get("face_energy", 4000)))
        self.var_side_w = tk.StringVar(value=str(st.get("side_energy", 3000)))
        self.var_top_w = tk.StringVar(value=str(st.get("top_energy", 300)))
        self.var_name = tk.StringVar(value=st.get("name", ""))
        self.var_outdir = tk.StringVar(value=st.get("outdir", DEFAULT_OUTDIR))
        self.var_restore = tk.BooleanVar(value=st.get("restore", True))
        self.var_fix = tk.StringVar(value=st.get("fix", FIX_LABELS["revert"]))
        self.var_blender = tk.StringVar(value=st.get("blender", "") or find_blender())

        P = dict(pady=5)
        row = 0
        ttk.Label(frm, text="灯光文件").grid(row=row, column=0, sticky="w", padx=(0, 10), **P)
        ttk.Entry(frm, textvariable=self.var_show).grid(row=row, column=1, columnspan=2, sticky="ew", **P)
        ttk.Button(frm, text="选择 .show.gz", command=self.pick_show).grid(row=row, column=3, sticky="e", padx=(8, 0), **P)
        row += 1

        ttk.Label(frm, text="或 cue XML").grid(row=row, column=0, sticky="w", padx=(0, 10), **P)
        ttk.Entry(frm, textvariable=self.var_xml).grid(row=row, column=1, columnspan=2, sticky="ew", **P)
        ttk.Button(frm, text="选择 XML", command=self.pick_xml).grid(row=row, column=3, sticky="e", padx=(8, 0), **P)
        row += 1

        ttk.Separator(frm, orient="horizontal").grid(row=row, column=0, columnspan=4, sticky="ew", pady=6)
        row += 1

        ttk.Label(frm, text="基础建模").grid(row=row, column=0, sticky="w", padx=(0, 10), **P)
        ttk.Entry(frm, textvariable=self.var_model).grid(row=row, column=1, columnspan=2, sticky="ew", **P)
        ttk.Button(frm, text="选择 .blend", command=self.pick_model).grid(row=row, column=3, sticky="e", padx=(8, 0), **P)
        row += 1

        ttk.Label(frm, text="大屏幕 MV").grid(row=row, column=0, sticky="w", padx=(0, 10), **P)
        ttk.Entry(frm, textvariable=self.var_mv).grid(row=row, column=1, columnspan=2, sticky="ew", **P)
        mvbox = ttk.Frame(frm)
        mvbox.grid(row=row, column=3, sticky="e", padx=(8, 0), **P)
        ttk.Button(mvbox, text="选择视频", command=self.pick_mv, width=10).pack(side="left")
        ttk.Button(mvbox, text="清空", command=lambda: self.var_mv.set(""), width=6).pack(side="left", padx=(6, 0))
        row += 1

        ttk.Label(frm, text="填了 MV 就自动按视频帧率对齐时间轴；不填则用 24 fps",
                  style="Sub.TLabel").grid(row=row, column=0, columnspan=4, sticky="w", pady=(0, 4))
        row += 1

        ttk.Label(frm, text="音频（可选）").grid(row=row, column=0, sticky="w", padx=(0, 10), **P)
        ttk.Entry(frm, textvariable=self.var_audio).grid(row=row, column=1, columnspan=2, sticky="ew", **P)
        abox = ttk.Frame(frm)
        abox.grid(row=row, column=3, sticky="e", padx=(8, 0), **P)
        ttk.Button(abox, text="选择音频", command=self.pick_audio, width=10).pack(side="left")
        ttk.Button(abox, text="清空", command=lambda: self.var_audio.set(""), width=6).pack(side="left", padx=(6, 0))
        row += 1

        ttk.Label(frm, text="视频材质带不出声音，选了音频会放进序列编辑器第 1 声道（从第 1 帧开始）",
                  style="Sub.TLabel").grid(row=row, column=0, columnspan=4, sticky="w", pady=(0, 4))
        row += 1

        ttk.Label(frm, text="100% 功率 W").grid(row=row, column=0, sticky="w", padx=(0, 10), **P)
        wbox = ttk.Frame(frm)
        wbox.grid(row=row, column=1, columnspan=3, sticky="w", **P)
        for txt, var in (("面光 7–14", self.var_face_w), ("耳光 1–6 / 15–20", self.var_side_w), ("顶光 21–46", self.var_top_w)):
            ttk.Label(wbox, text=txt, style="Sub.TLabel").pack(side="left", padx=(0, 4))
            ttk.Entry(wbox, textvariable=var, width=7).pack(side="left", padx=(0, 14))
        row += 1

        ttk.Label(frm, text="输出名称").grid(row=row, column=0, sticky="w", padx=(0, 10), **P)
        ttk.Entry(frm, textvariable=self.var_name).grid(row=row, column=1, columnspan=2, sticky="ew", **P)
        ttk.Label(frm, text="*.blend", style="Sub.TLabel").grid(row=row, column=3, sticky="w", padx=(8, 0), **P)
        row += 1

        ttk.Label(frm, text="保存目录").grid(row=row, column=0, sticky="w", padx=(0, 10), **P)
        ttk.Entry(frm, textvariable=self.var_outdir).grid(row=row, column=1, columnspan=2, sticky="ew", **P)
        ttk.Button(frm, text="选择目录", command=self.pick_outdir).grid(row=row, column=3, sticky="e", padx=(8, 0), **P)
        row += 1

        ttk.Label(frm, text="Blender").grid(row=row, column=0, sticky="w", padx=(0, 10), **P)
        ttk.Entry(frm, textvariable=self.var_blender).grid(row=row, column=1, columnspan=2, sticky="ew", **P)
        ttk.Button(frm, text="选择程序", command=self.pick_blender).grid(row=row, column=3, sticky="e", padx=(8, 0), **P)
        row += 1

        ttk.Label(frm, text="坏灯处理").grid(row=row, column=0, sticky="w", padx=(0, 10), **P)
        self.cmb_fix = ttk.Combobox(frm, textvariable=self.var_fix, state="readonly",
                                    values=[FIX_LABELS["revert"], FIX_LABELS["simulate"], FIX_LABELS["none"]])
        self.cmb_fix.grid(row=row, column=1, columnspan=3, sticky="ew", **P)
        row += 1

        ttk.Checkbutton(frm, text="跑完把控台切回原来的 show（会先 SaveShow 一次来识别当前 show）",
                        variable=self.var_restore).grid(row=row, column=0, columnspan=4, sticky="w", pady=(4, 0))
        row += 1

        bar = ttk.Frame(frm)
        bar.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(12, 8))
        self.btn_run = ttk.Button(bar, text="开始烘焙", style="Run.TButton", command=self.run)
        self.btn_run.pack(side="left")
        self.btn_open = ttk.Button(bar, text="打开输出文件夹", command=self.open_out, state="disabled")
        self.btn_open.pack(side="left", padx=10)
        self.lbl = ttk.Label(bar, text="", style="Sub.TLabel")
        self.lbl.pack(side="left", padx=6)
        row += 1

        self.log = tk.Text(frm, height=14, wrap="word", relief="solid", borderwidth=1,
                           font=("Consolas", 9), background="#fbfbfb")
        self.log.grid(row=row, column=0, columnspan=4, sticky="nsew")
        frm.rowconfigure(row, weight=1)
        sb = ttk.Scrollbar(frm, orient="vertical", command=self.log.yview)
        sb.grid(row=row, column=4, sticky="ns")
        self.log.configure(yscrollcommand=sb.set)

        self.root.after(100, self.pump)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---------- 设置 ----------
    def load_settings(self):
        try:
            with open(SETTINGS, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def save_settings(self):
        data = {
            "show": self.var_show.get(), "xml": self.var_xml.get(),
            "model": self.var_model.get(), "mv": self.var_mv.get(),
            "audio": self.var_audio.get(),
            "face_energy": self.var_face_w.get(), "side_energy": self.var_side_w.get(),
            "top_energy": self.var_top_w.get(),
            "name": self.var_name.get(), "outdir": self.var_outdir.get(),
            "restore": bool(self.var_restore.get()), "blender": self.var_blender.get(),
            "fix": self.var_fix.get(),
        }
        try:
            with open(SETTINGS, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    def on_close(self):
        self.save_settings()
        self.root.destroy()

    # ---------- 选择 ----------
    def pick_show(self):
        p = filedialog.askopenfilename(title="选择灯光文件", filetypes=[("MA2 show", "*.show.gz"), ("所有文件", "*.*")])
        if p:
            self.var_show.set(p)
            if not self.var_name.get():
                self.var_name.set(os.path.basename(p).replace(".show.gz", "") + "-预览")

    def pick_xml(self):
        p = filedialog.askopenfilename(title="选择 cue XML", filetypes=[("XML", "*.xml"), ("所有文件", "*.*")])
        if p:
            self.var_xml.set(p)

    def pick_model(self):
        p = filedialog.askopenfilename(title="选择基础建模", filetypes=[("Blender", "*.blend")])
        if p:
            self.var_model.set(p)

    def pick_mv(self):
        p = filedialog.askopenfilename(title="选择大屏幕 MV",
                                       filetypes=[("视频", "*.mp4 *.mov *.avi *.mkv *.webm"), ("所有文件", "*.*")])
        if p:
            self.var_mv.set(p)

    def pick_audio(self):
        p = filedialog.askopenfilename(title="选择音频",
                                       filetypes=[("音频", "*.mp3 *.wav *.flac *.ogg *.m4a *.aac *.wma"),
                                                  ("所有文件", "*.*")])
        if p:
            self.var_audio.set(p)

    def pick_outdir(self):
        p = filedialog.askdirectory(title="选择保存目录")
        if p:
            self.var_outdir.set(p)

    def pick_blender(self):
        p = filedialog.askopenfilename(title="选择 blender.exe", filetypes=[("Blender", "*.exe")])
        if p:
            self.var_blender.set(p)

    # ---------- 日志 ----------
    def add_log(self, text):
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")

    def pump(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self.add_log(payload)
                elif kind == "status":
                    self.lbl.configure(text=payload)
                elif kind == "done":
                    self.finish(payload)
        except queue.Empty:
            pass
        self.root.after(100, self.pump)

    def open_out(self):
        d = os.path.dirname(self.last_out) if self.last_out else self.var_outdir.get()
        if d and os.path.isdir(d):
            subprocess.Popen(["explorer.exe", d])

    # ---------- 主流程 ----------
    def run(self):
        if self.busy:
            return
        show, xml, model = self.var_show.get().strip(), self.var_xml.get().strip(), self.var_model.get().strip()
        name, outdir = self.var_name.get().strip(), self.var_outdir.get().strip()
        blender = self.var_blender.get().strip()

        if not xml and not show:
            messagebox.showwarning("缺东西", "请先选择 .show.gz（或已有的 cue XML）。")
            return
        if show and not os.path.exists(show):
            messagebox.showwarning("文件不存在", show)
            return
        if xml and not os.path.exists(xml):
            messagebox.showwarning("文件不存在", xml)
            return
        if not os.path.exists(model):
            messagebox.showwarning("基础建模不存在", model)
            return
        if not blender or not os.path.exists(blender):
            messagebox.showwarning("找不到 Blender", "请指定 blender.exe 的位置。")
            return
        if not name:
            messagebox.showwarning("缺名字", "请输入输出名称。")
            return
        name = name[:-6] if name.lower().endswith(".blend") else name
        out = os.path.join(outdir, name + ".blend")
        if os.path.exists(out) and not messagebox.askyesno("已存在", "目标文件已存在，要覆盖吗？\n%s" % out):
            return

        self.busy = True
        self.btn_run.configure(state="disabled")
        self.btn_open.configure(state="disabled")
        self.log.delete("1.0", "end")
        self.add_log("=== 开始 ===")

        args = dict(xml=xml, show=show, model=model, out=out, mv=self.var_mv.get().strip(),
                    audio=self.var_audio.get().strip(),
                    face_energy=self.var_face_w.get().strip() or "4000",
                    side_energy=self.var_side_w.get().strip() or "3000",
                    top_energy=self.var_top_w.get().strip() or "300",
                    restore=bool(self.var_restore.get()), blender=blender, fix=self.var_fix.get())
        threading.Thread(target=self.worker, args=(args,), daemon=True).start()

    def worker(self, a):
        try:
            xml = a["xml"]
            if not xml:
                self.q.put(("status", "正在从控台导出 cue…"))
                sys.path.insert(0, HERE)
                import ma2_export
                self.q.put(("log", "连接控台 127.0.0.1:30000 …"))
                xml, show_name, n, prev = ma2_export.prepare_cue_xml(
                    a["show"], lambda m: self.q.put(("log", m)), restore=a["restore"])
                self.q.put(("log", "cue XML：%s（%d 条）" % (xml, n)))
            else:
                self.q.put(("log", "使用现成 cue XML：%s" % xml))

            fix_label = a.get("fix") or FIX_LABELS["revert"]
            fix_mode = next((k for k, v in FIX_LABELS.items() if v == fix_label), "revert")
            job = {"xml": xml, "out": a["out"], "mv": a["mv"], "fps": 24,
                   "audio": a["audio"],
                   "face_energy": a["face_energy"], "side_energy": a["side_energy"], "top_energy": a["top_energy"],
                   "warm_k": 3200.0, "cool_k": 6500.0, "white_k": 5600.0,
                   "fixmode": fix_mode}
            self.q.put(("log", "坏灯处理：%s" % fix_label))
            fd, job_path = tempfile.mkstemp(suffix=".json", prefix="bakejob_")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(job, f, ensure_ascii=False)

            self.q.put(("status", "Blender 正在烘焙…"))
            self.q.put(("log", "启动 Blender：%s" % a["blender"]))
            cmd = [a["blender"], "-b", a["model"], "--python", BLENDER_SCRIPT, "--", job_path]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    universal_newlines=True, encoding="utf-8", errors="replace",
                                    creationflags=0x08000000)
            for line in proc.stdout:
                line = line.rstrip()
                if not line:
                    continue
                if line.startswith(("Read blend", "Blender", "Reloading", "Info:", "Warning:")) and "BAKE" not in line:
                    continue
                self.q.put(("log", line))
            proc.wait()

            result = {}
            rp = a["out"] + ".result.json"
            if os.path.exists(rp):
                with open(rp, "r", encoding="utf-8") as f:
                    result = json.load(f)
                os.remove(rp)
            if result.get("ok"):
                info = ""
                mv = result.get("mv")
                if mv:
                    info = "MV %.3f fps / %d 帧（%.1f 秒）" % (mv.get("fps", 0), mv.get("frames", 0), mv.get("seconds", 0))
                    self.q.put(("log", "成片帧率：%s ÷ %s = %.3f fps；MV %s"
                                % (result.get("fps"), result.get("fps_base"), (result.get("fps", 24) / result.get("fps_base", 1.0)), info)))
                self.q.put(("done", ("ok", a["out"], result.get("frames"))))
            else:
                self.q.put(("done", ("fail", result.get("error") or "Blender 退出码 %s" % proc.returncode, None)))
        except Exception as e:
            self.q.put(("done", ("fail", "%s: %s" % (type(e).__name__, e), None)))

    def finish(self, payload):
        kind, a, b = payload
        self.busy = False
        self.btn_run.configure(state="normal")
        if kind == "ok":
            self.last_out = a
            self.btn_open.configure(state="normal")
            self.lbl.configure(text="完成")
            self.add_log("=== 完成：%s（%s 帧）===" % (a, b))
            messagebox.showinfo("完成", "已生成：\n%s\n\n时间轴 1–%s 帧，打开后按空格播放。" % (a, b))
        else:
            self.lbl.configure(text="失败")
            self.add_log("=== 失败：%s ===" % a)
            messagebox.showerror("失败", a)


def main():
    root = tk.Tk()
    try:
        root.iconbitmap(default="")
    except Exception:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
