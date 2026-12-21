# -*- coding: utf-8 -*-
"""MA2 侧：把 .show.gz 里的 cue 列表导出成 XML。

只依赖标准库，给 bake_gui.py 调用。

流程：
  1. 把 .show.gz 复制进控台的 shows 目录（LoadShow 只能按 show 名加载）
  2. 记住控台当前 show（靠 SaveShow 后哪个文件的 mtime 变了来判断）
  3. LoadShow 目标 show
  4. 找出带 sequence 的 executor，Export Cue 1 Thru 999 到 importexport\\xxx.xml
  5. 把原来的 show 加载回去
"""

import os
import re
import shutil
import socket
import time
import xml.etree.ElementTree as ET

GMA = os.environ.get("MA2_GMA_DIR") or r"C:\ProgramData\MA Lighting Technologies\grandma\gma2_V_3.9.60"
SHOWS_DIR = os.path.join(GMA, "shows")
EXPORT_DIR = os.path.join(GMA, "importexport")

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class Ma2Error(RuntimeError):
    pass


class Ma2(object):
    def __init__(self, host="127.0.0.1", port=30000, user="administrator", password="admin"):
        self.host, self.port = host, port
        self.user, self.password = user, password
        self.sock = None
        self.buf = ""

    # ---------- 底层 ----------
    def connect(self):
        try:
            self.sock = socket.create_connection((self.host, self.port), 10)
        except OSError as e:
            raise Ma2Error("连不上控台 %s:%s（%s）。请确认 grandMA2 onPC 已启动。" % (self.host, self.port, e))
        self.sock.settimeout(0.3)
        banner = self._read(1.2)
        if "Remote commandline disabled" in banner:
            raise Ma2Error(
                "控台的远程命令行没开。请在控台执行：\n"
                '    Assign "Global" /Telnet="Login Enabled"\n'
                "然后重试。")
        self._send("login %s %s" % (self.user, self.password))
        time.sleep(0.8)
        got = self._read(1.5)
        if "Logged in" not in got:
            raise Ma2Error("控台登录失败，检查用户名/密码（当前 %s / %s）。输出：%s"
                           % (self.user, self.password, got.strip()[:200]))

    def _send(self, line):
        self.sock.sendall((line + "\r\n").encode("utf-8"))

    def _read(self, duration):
        end = time.time() + duration
        data = b""
        while time.time() < end:
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            if not chunk:
                break
            data += chunk
        return ANSI.sub("", data.decode("utf-8", "replace"))

    def cmd(self, line, wait=0.6):
        self._send(line)
        text = self._read(wait)
        self.buf += text
        return text

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


# ---------- show 文件 ----------
def snapshot_shows():
    out = {}
    if not os.path.isdir(SHOWS_DIR):
        raise Ma2Error("找不到控台 shows 目录：%s" % SHOWS_DIR)
    for fn in os.listdir(SHOWS_DIR):
        if fn.lower().endswith(".show.gz"):
            p = os.path.join(SHOWS_DIR, fn)
            try:
                out[fn[:-len(".show.gz")]] = (os.path.getmtime(p), os.path.getsize(p))
            except OSError:
                pass
    return out


def current_show(ma2, log):
    """用 SaveShow（不带名字）找出控台当前载入的 show 名。"""
    before = snapshot_shows()
    ma2.cmd("SaveShow /noconfirm", 1.0)
    for _ in range(60):
        after = snapshot_shows()
        changed = [n for n, v in after.items() if before.get(n) != v]
        if changed:
            log("控台当前 show：%s" % changed[0])
            return changed[0]
        time.sleep(0.25)
    log("（没判断出控台当前 show，跑完不会自动切回去）")
    return None


def install_show(show_path, log):
    """.show.gz 必须在 shows 目录里才能 LoadShow；不在就复制进去。返回 show 名。"""
    base = os.path.basename(show_path)
    if not base.lower().endswith(".show.gz"):
        raise Ma2Error("请选择 .show.gz 文件：%s" % base)
    name = base[:-len(".show.gz")]
    dst = os.path.join(SHOWS_DIR, base)
    if os.path.abspath(show_path).lower() != os.path.abspath(dst).lower():
        shutil.copy2(show_path, dst)
        log("已把 show 复制进控台目录：%s" % dst)
    return name


def load_show(ma2, name, log):
    log("正在载入 show：%s（约 10 秒）" % name)
    ma2.cmd('LoadShow "%s" /noconfirm' % name, 2.0)
    time.sleep(6.0)
    # 等控台能正常回话
    for _ in range(20):
        txt = ma2.cmd("List Executor", 1.2)
        if txt.strip():
            return
        time.sleep(1.0)
    raise Ma2Error("载入 show 后控台没有响应，可能还在加载，可稍后重试。")


def executors_with_sequence(ma2):
    txt = ma2.cmd("List Executor", 2.0)
    res = []
    for line in txt.splitlines():
        m = re.search(r"\bExec\s+([0-9.]+)\b.*?\bSequence=Seq\s+(\d+)", line)
        if m:
            res.append(m.group(1))
    return res


def list_has_cues(ma2, executor):
    txt = ma2.cmd("List Cue Executor %s" % executor, 8.0)
    nums = set()
    for line in txt.splitlines():
        p = line.split()
        if len(p) > 1 and p[0] == "Cue":
            try:
                nums.add(float(p[1]))
            except ValueError:
                pass
    return len(nums)


def export_cues(ma2, executor, name, log):
    path = os.path.join(EXPORT_DIR, name + ".xml")
    if os.path.exists(path):
        os.remove(path)
    log("导出 cue：executor %s → %s.xml" % (executor, name))
    ma2.cmd('Export Cue 1 Thru 999 Executor %s "%s"' % (executor, name), 1.5)
    for _ in range(120):
        if os.path.exists(path) and os.path.getsize(path) > 1000:
            time.sleep(0.2)
            return path
        time.sleep(0.15)
    raise Ma2Error("导出超时：控台没有写出 %s。若弹出 Overwrite 对话框，请先删掉同名文件。" % path)


def count_cues(xml_path):
    try:
        root = ET.parse(xml_path).getroot()
        return len(root.findall("{*}Cue"))
    except Exception:
        return 0


# ---------- 主流程 ----------
def prepare_cue_xml(show_path, log, restore=True, tmp_name="bakery_cues"):
    """返回 (xml_path, show_name, cue_count, restored_show_name)"""
    ma2 = Ma2()
    ma2.connect()
    prev = None
    try:
        prev = current_show(ma2, log) if restore else None
        name = install_show(show_path, log)
        load_show(ma2, name, log)

        execs = executors_with_sequence(ma2)
        if not execs:
            raise Ma2Error("这个 show 里没有任何 sequence（executor 上都没挂 cue）。\n"
                           "灯光本还没做 cue 的话，先在我们的控制台里排几条再保存。")
        log("带 sequence 的 executor：%s" % ", ".join(execs))

        best, best_n, best_xml = None, -1, None
        for ex in execs:
            n = list_has_cues(ma2, ex)
            log("  executor %s：%d 条 cue" % (ex, n))
            if n > best_n:
                best, best_n = ex, n
        if best_n <= 0:
            raise Ma2Error("executor 上都没有 cue。")
        best_xml = export_cues(ma2, best, tmp_name, log)
        log("使用 executor %s，共 %d 条 cue" % (best, count_cues(best_xml)))
        return best_xml, name, count_cues(best_xml), prev
    finally:
        if restore and prev:
            try:
                log("切回原来的 show：%s" % prev)
                ma2.cmd('LoadShow "%s" /noconfirm' % prev, 2.0)
                time.sleep(5.0)
            except Exception as e:
                log("切回 show 失败：%s（可在控台上手动 LoadShow %s）" % (e, prev))
        ma2.close()
