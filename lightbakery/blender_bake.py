# -*- coding: utf-8 -*-
"""在 Blender 里跑：把 cue XML 烘焙成灯光关键帧，可选换大屏幕 MV，然后另存。

用法（由 bake_gui.py 调用）：
    blender -b <基础建模.blend> --python blender_bake.py -- <job.json>

job.json:
{
  "xml":      "...\\bakery_cues.xml",
  "out":      "...\\输出.blend",
  "mv":       "...\\pv.mp4"     或 "",
  "fps":      24,
  "max_energy": 1200.0,
  "warm_k": 3200.0, "cool_k": 6500.0, "white_k": 5600.0
}
结果写到 <out>.result.json。
"""

import json
import os
import re
import sys
import traceback
import xml.etree.ElementTree as ET

import bpy

RESULT = {"ok": False, "error": "", "log": []}
MAX_FRAME = 1.0


def L(msg):
    RESULT["log"].append(msg)
    print(msg)


def arg_job():
    argv = sys.argv
    if "--" not in argv:
        raise RuntimeError("缺少 job.json 参数")
    with open(argv[argv.index("--") + 1], "r", encoding="utf-8") as f:
        return json.load(f)


def parse_cues(xml_path):
    root = ET.parse(xml_path).getroot()
    cues = []
    for c in root.findall("{*}Cue"):
        part = c.find("{*}CuePart")
        trig = c.find("{*}Trigger")
        num = c.find("{*}Number")
        fade = float(part.get("basic_fade") or 0) if part is not None else 0.0
        delta = float(trig.get("data_f") or 0) if trig is not None else 0.0
        name = (part.get("name") if part is not None else "") or ""
        chans = []
        for cd in c.findall(".//{*}CueData"):
            ch = cd.find("{*}Channel")
            v = cd.find("{*}Value")
            if ch is None or v is None:
                continue
            try:
                chans.append((int(ch.get("fixture_id")), ch.get("attribute_name"), float(v.text)))
            except (TypeError, ValueError):
                pass
        cues.append({
            "no": int(num.get("number")) if num is not None else len(cues) + 1,
            "delta": delta, "fade": fade, "name": name, "ch": chans,
        })
    t = 0.0
    for i, c in enumerate(cues):
        if i > 0:
            t += c["delta"]
        c["t"] = round(t, 3)
    return cues, t


def collect_events(cues, fps):
    """把 cue 转成每条通道的关键帧。

    注意：后一条 cue 若在前一条的 fade 结束前就动了同一条通道，要先把前一条的过渡
    「掐断」在交叠处（取当时的插值），否则前一条 fade 的终点关键帧会落在后面，
    表现为「已经黑了又亮回来」。
    """
    events, used = {}, set()
    for c in cues:
        t0, f = c["t"], c["fade"]
        for fid, attr, val in c["ch"]:
            key = (fid, attr)
            used.add(key)
            ev = events.setdefault(key, [(0.0, 0.0)])
            cur = sample(ev, t0)
            ev[:] = [k for k in ev if k[0] < t0 - 1e-9]
            if not ev or ev[-1][0] < t0 - 1e-9:
                ev.append((t0, cur))
            if f <= 0.0001:
                pre = max(0.0, t0 - 1.0 / fps)
                if pre < t0 - 1e-9:
                    ev.insert(len(ev) - 1, (pre, cur))
                ev.append((t0, val))
            else:
                ev.append((t0 + f, val))
    for key in used:
        clean = []
        for tt, vv in sorted(events[key], key=lambda x: x[0]):
            if clean and abs(tt - clean[-1][0]) < 1e-6:
                clean[-1] = (tt, vv)
            else:
                clean.append((tt, vv))
        events[key] = clean
    return events


def sample(ev, t):
    if not ev:
        return 0.0
    if t <= ev[0][0]:
        return ev[0][1]
    for i in range(1, len(ev)):
        if t <= ev[i][0]:
            t0, v0 = ev[i - 1]
            t1, v1 = ev[i]
            if t1 - t0 < 1e-9:
                return v1
            k = (t - t0) / (t1 - t0)
            return v0 + (v1 - v0) * k
    return ev[-1][1]


# 现场坏灯：26 坏了 1/3 绿、27/28 坏 2/3、39-41 全坏（绿通道死掉）
BROKEN_G = {26: 1.0 / 3.0, 27: 2.0 / 3.0, 28: 2.0 / 3.0, 39: 1.0, 40: 1.0, 41: 1.0}
# 生成 cue 时给这几台灯做的暖白补偿值，以及补偿前的正常暖白
COMP_WARM = (50.0, 55.0, 0.0)
WARM = (100.0, 55.0, 15.0)


def apply_fix(fid, vals, mode):
    """按坏灯处理模式修正某台灯某时刻的 RGB（0-100）。"""
    if mode == "none" or fid not in BROKEN_G:
        return vals
    r, g, b = vals
    if mode == "revert":
        if abs(r - COMP_WARM[0]) < 1.5 and abs(g - COMP_WARM[1]) < 1.5 and abs(b - COMP_WARM[2]) < 1.5:
            return [WARM[0], WARM[1], WARM[2]]
        return vals
    if mode == "simulate":
        return [r, g * (1.0 - BROKEN_G[fid]), b]
    return vals


def keyed(idblock, path, index, ev, fps, scale=1.0):
    if not ev:
        return
    ad = idblock.animation_data or idblock.animation_data_create()
    if ad.action is None:
        ad.action = bpy.data.actions.new(idblock.name + "_anim")
    fc = ad.action.fcurves.find(path, index=index)
    if fc is not None:
        ad.action.fcurves.remove(fc)
    fc = ad.action.fcurves.new(path, index=index)
    fc.keyframe_points.add(len(ev))
    co = []
    global MAX_FRAME
    for tt, vv in ev:
        fnum = tt * fps + 1.0
        if fnum > MAX_FRAME:
            MAX_FRAME = fnum
        co.extend((fnum, vv * scale))
    fc.keyframe_points.foreach_set("co", co)
    for kp in fc.keyframe_points:
        kp.interpolation = "LINEAR"
    fc.update()
    # Blender 4.4+：不绑定 action slot，动画不生效
    if ad.action_slot is None and len(ad.action.slots):
        ad.action_slot = ad.action.slots[0]


def find_lights():
    lights, bodies = {}, []
    for o in bpy.data.objects:
        if o.type == "LIGHT":
            m = re.match(r"^(\d+)号灯$", o.name) or re.match(r"^PAR-(\d{2})_DMX_Light$", o.name)
            if m:
                lights[int(m.group(1))] = o
        elif o.type == "MESH":
            if re.match(r"^\d+号灯体$", o.name) or re.match(r"^PAR-\d{2}$", o.name):
                bodies.append(o)
    return lights, bodies


def probe_movie(path):
    """读出视频的帧率和总帧数（用 Blender 自带的 movieclip 解析，不依赖 ffprobe）。"""
    clip = bpy.data.movieclips.load(path)
    info = {
        "path": path,
        "fps": float(clip.fps or 0.0),
        "frames": int(clip.frame_duration or 0),
        "w": int(clip.size[0]),
        "h": int(clip.size[1]),
    }
    info["seconds"] = (info["frames"] / info["fps"]) if info["fps"] > 0 else 0.0
    try:
        bpy.data.movieclips.remove(clip)
    except Exception:
        pass
    return info


def _screen_nodes():
    """找出「大屏幕」用的图像纹理节点。

    顺序：① 名字带「屏」的物体上的 TEX_IMAGE；② 连到 Principled 的 Emission Color 的 TEX_IMAGE；
    ③ 全场景里 source==MOVIE 的图像节点（老模型的兜底）。
    这样模型里屏幕贴的是静帧（比如 test.png）也能被替换成视频。
    """
    mats = []

    def add_mat(m):
        if m and m not in mats:
            mats.append(m)

    for ob in bpy.data.objects:
        if ob.type == "MESH" and "屏" in ob.name:
            for slot in ob.material_slots:
                add_mat(slot.material)
    for m in bpy.data.materials:
        if "屏" in m.name:
            add_mat(m)

    nodes = []
    for m in mats:
        if not (m.use_nodes and m.node_tree):
            continue
        for n in m.node_tree.nodes:
            if n.type == "TEX_IMAGE":
                nodes.append(n)
    if nodes:
        return nodes, "按物体/材质名（%s）" % ", ".join(m.name for m in mats)

    for m in bpy.data.materials:
        if not (m.use_nodes and m.node_tree):
            continue
        for n in m.node_tree.nodes:
            if n.type != "TEX_IMAGE":
                continue
            for sock in n.outputs:
                for l in sock.links:
                    if l.to_node.type == "BSDF_PRINCIPLED" and l.to_socket.name in ("Emission Color", "Base Color"):
                        nodes.append(n)
    if nodes:
        return nodes, "按「连到自发光/基础色」的贴图节点"

    for m in bpy.data.materials:
        if not (m.use_nodes and m.node_tree):
            continue
        for n in m.node_tree.nodes:
            img = getattr(n, "image", None)
            if n.type == "TEX_IMAGE" and img and img.source == "MOVIE":
                nodes.append(n)
    if nodes:
        return nodes, "按 MOVIE 图像兜底"

    for g in bpy.data.node_groups:                    # 贴图节点藏在节点组里的情况
        for n in g.nodes:
            if n.type == "TEX_IMAGE":
                nodes.append(n)
    return nodes, "按节点组兜底"


def set_movie(path, fps_eff=24.0):
    """把大屏幕的贴图换成指定视频（静帧贴图也能换）。"""
    nodes, how = _screen_nodes()
    if not nodes:
        L("  ! 这个建模里找不到大屏幕的贴图节点，跳过 MV 替换")
        return []

    try:
        img = bpy.data.images.load(path, check_existing=True)
    except Exception as e:
        L("  ! 载入视频失败：%s" % e)
        return []
    if img.source != "MOVIE":
        L("  ! %s 载入后不是 MOVIE（source=%s），可能不是视频文件" % (os.path.basename(path), img.source))
    try:
        img.colorspace_settings.name = "sRGB"
    except Exception:
        pass

    changed = []
    dropped = []
    for node in nodes:
        old = getattr(node, "image", None)
        try:
            node.image = img
        except Exception as e:
            L("  ! 替换贴图失败（%s）：%s" % (node.name, e))
            continue
        iu = getattr(node, "image_user", None)
        if iu:
            iu.frame_offset = 0
            iu.use_auto_refresh = True
            iu.use_cyclic = False                     # 放完停在最后一帧
            if img.frame_duration:
                iu.frame_duration = img.frame_duration
        changed.append("%s(%s→%s)" % (node.name, old.name if old else "空", img.name))
        if old and old is not img and old.name != "Render Result" and old.users == 0:
            try:                                          # 静帧没人用了就清掉
                bpy.data.images.remove(old)
                dropped.append(old.name)
            except Exception:
                pass

    if changed:
        for name in dropped:
            old = bpy.data.images.get(name)
            if old and old.users == 0 and old is not img:
                try:
                    bpy.data.images.remove(old)
                except Exception:
                    pass
        if dropped:
            L("  原来的屏幕静帧已无引用，顺手清掉：%s" % ", ".join(dropped))
        L("  大屏幕 MV → %s（定位方式：%s；替换 %d 个贴图节点：%s）"
          % (os.path.basename(path), how, len(changed), ", ".join(changed)))
    else:
        L("  ! 找到了屏幕贴图节点但一个都没换成")
    return changed


def set_audio(path):
    """把音频放成序列编辑器的声音条（Blender 从视频材质里拿不到音频）。"""
    sc = bpy.context.scene
    try:
        se = sc.sequence_editor_create()
    except Exception as e:
        L("  ! 建序列编辑器失败：%s" % e)
        return None
    strips = getattr(se, "strips", None)
    if strips is None:
        strips = getattr(se, "sequences", None)     # Blender 4.4 之前叫 sequences
    if strips is None:
        L("  ! 这个 Blender 版本的序列编辑器接口认不出来，跳过音频")
        return None
    for s in list(strips):                          # 换音频时先清掉旧的
        if getattr(s, "type", "") == "SOUND":
            strips.remove(s)
    try:
        snd = strips.new_sound(name=os.path.basename(path), filepath=path, channel=1, frame_start=1)
    except TypeError:
        snd = strips.new_sound(os.path.basename(path), path, 1, 1)
    try:
        snd.sound.use_memory_cache = True           # 播放时读进内存，换电脑也能响
    except Exception:
        pass
    try:
        if not snd.sound.packed_file:               # 打包进 .blend，不用带音频文件
            snd.sound.pack()
    except Exception as e:
        L("  ! 音频打包失败（文件仍按路径引用）：%s" % e)
    sc.audio_volume = 1.0
    dur = getattr(snd, "frame_final_duration", 0) or 0
    L("  音频 → 序列编辑器第 1 声道：%s（%d 帧 ≈ %.1f 秒）"
      % (os.path.basename(path), dur, dur / max(1e-6, sc.render.fps / sc.render.fps_base)))
    return snd


def max_energy_for(fid, face_w=4000.0, side_w=3000.0, top_w=300.0):
    """按灯具分组给 100% 时的功率（瓦）：面光 7–14 / 耳光 1–6、15–20 / 顶光 21–46。"""
    if 7 <= fid <= 14:
        return face_w
    if 1 <= fid <= 6 or 15 <= fid <= 20:
        return side_w
    return top_w


def main():
    job = arg_job()
    fps_want = int(job.get("fps", 24))
    face_w = float(job.get("face_energy", 4000.0))      # 面光 7–14
    side_w = float(job.get("side_energy", 3000.0))      # 耳光 1–6、15–20
    top_w = float(job.get("top_energy", 300.0))         # 顶光 21–46
    warm_k = float(job.get("warm_k", 3200.0))
    cool_k = float(job.get("cool_k", 6500.0))
    white_k = float(job.get("white_k", 5600.0))
    fixmode = str(job.get("fixmode", "revert"))
    L("功率标定（DIM 100%%）：面光 7–14 = %.0f W / 耳光 1–6、15–20 = %.0f W / 顶光 21–46 = %.0f W"
      % (face_w, side_w, top_w))

    # 先探一下 MV：有视频就用视频的帧率，让屏幕上的画面和控制台时间一一对应
    mv = job.get("mv") or ""
    mv_info = None
    if mv and os.path.exists(mv):
        try:
            mv_info = probe_movie(mv)
            L("MV 探测：%s  %.3f fps / %d 帧 / %.1f 秒 / %dx%d"
              % (os.path.basename(mv), mv_info["fps"], mv_info["frames"],
                 mv_info["seconds"], mv_info["w"], mv_info["h"]))
        except Exception as e:
            L("  ! 读不出 MV 的帧率（%s），按默认 %d fps 处理" % (e, fps_want))
            mv_info = None

    fps = fps_want
    fps_base = 1.0
    if mv_info and mv_info["fps"] > 1.0:
        fps = max(1, int(round(mv_info["fps"])))
        fps_base = round(fps / mv_info["fps"], 6)      # 23.976 → 24 / 1.001
        L("按 MV 帧率对齐：%d ÷ %s = %.3f fps" % (fps, fps_base, fps / fps_base))
    fps_eff = fps / fps_base

    L("读 cue XML：%s" % job["xml"])
    cues, total = parse_cues(job["xml"])
    L("共 %d 条 cue，总长 %.1f 秒" % (len(cues), total))

    events = collect_events(cues, fps_eff)
    L("通道轨道 %d 条，关键帧 %d 个" % (len(events), sum(len(v) for v in events.values())))

    lights, bodies = find_lights()
    L("找到灯光 %d 盏、灯体 %d 个" % (len(lights), len(bodies)))
    if not lights:
        raise RuntimeError("这个 .blend 里没找到名字像「1号灯」或「PAR-01_DMX_Light」的灯光对象。")
    for b in bodies:                      # 灯体外壳挡光
        b.visible_shadow = False

    vario = set(range(7, 15))
    for fid, light in lights.items():
        d = light.data
        d.use_shadow = True
        keyed(d, "energy", 0, events.get((fid, "DIM"), []), fps_eff,
              scale=max_energy_for(fid, face_w, side_w, top_w) / 100.0)
        if fid in vario:
            warm = events.get((fid, "COLORRGB6"), [])
            cool = events.get((fid, "COLORRGB7"), [])
            white = events.get((fid, "COLORRGB5"), [])
            d.use_temperature = True
            d.color = (1.0, 1.0, 1.0)

            def kelv(w, c, wh):
                tot = w + c + wh
                if tot < 1e-6:
                    return white_k
                return (w * warm_k + c * cool_k + wh * white_k) / tot

            if white:
                times = sorted({t for ev in (warm, cool, white) for t, _ in ev})
                merged = [(t, kelv(sample(warm, t), sample(cool, t), sample(white, t))) for t in times]
            elif warm or cool:
                times = sorted({t for ev in (warm, cool) for t, _ in ev})
                merged = [(t, kelv(sample(warm, t), sample(cool, t), 0.0)) for t in times]
            else:
                merged = []
            keyed(d, "temperature", 0, merged, fps_eff)
        else:
            d.use_temperature = False
            r = events.get((fid, "COLORRGB1"), [])
            g = events.get((fid, "COLORRGB2"), [])
            b = events.get((fid, "COLORRGB3"), [])
            times = sorted({t for ev in (r, g, b) for t, _ in ev})
            for idx, ev in ((0, r), (1, g), (2, b)):
                if not ev:
                    continue
                pts = []
                for t in times:
                    vals = apply_fix(fid, [sample(r, t), sample(g, t), sample(b, t)], fixmode)
                    v = 1.0 if sum(vals) < 0.5 else vals[idx] / 100.0
                    pts.append((t, v))
                keyed(d, "color", idx, pts, fps_eff)

    sc = bpy.context.scene
    sc.render.fps = fps
    sc.render.fps_base = fps_base
    sc.frame_start = 1
    light_frames = int(round(total * fps_eff)) + 1
    mv_frames = int(round(mv_info["frames"] * 1.0)) if mv_info else 0
    key_frames = int(MAX_FRAME) + 1
    sc.frame_end = max(light_frames, mv_frames, key_frames)
    if sc.render.engine not in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE", "CYCLES"):
        sc.render.engine = "BLENDER_EEVEE_NEXT"
    L("时间轴：1 – %d 帧 @ %d/%s fps（%.3f fps，%.1f 秒）"
      % (sc.frame_end, fps, fps_base, fps_eff, sc.frame_end / fps_eff))
    if mv_info:
        L("  灯光 %d 帧 / MV %d 帧 / 关键帧到 %d → 取最长" % (light_frames, mv_frames, key_frames))
        if mv_frames > light_frames:
            L("  ! MV 比灯光长 %.1f 秒，末尾会停在最后一帧灯光上"
              % ((mv_frames - light_frames) / fps_eff))

    mv = job.get("mv") or ""
    if mv:
        if os.path.exists(mv):
            set_movie(mv, fps_eff)
        else:
            L("  ! MV 文件不存在，跳过：%s" % mv)

    audio = job.get("audio") or ""
    if audio:
        if os.path.exists(audio):
            set_audio(audio)
        else:
            L("  ! 音频文件不存在，跳过：%s" % audio)

    out = job["out"]
    os.makedirs(os.path.dirname(out), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out)
    L("已保存：%s" % out)
    RESULT["ok"] = True
    RESULT["out"] = out
    RESULT["frames"] = sc.frame_end
    RESULT["fps"] = fps
    RESULT["fps_base"] = fps_base
    RESULT["mv"] = mv_info
    RESULT["audio"] = os.path.basename(audio) if (audio and os.path.exists(audio)) else ""
    RESULT["energy"] = {"face": face_w, "side": side_w, "top": top_w}


try:
    main()
except Exception as e:
    RESULT["ok"] = False
    RESULT["error"] = "%s: %s" % (type(e).__name__, e)
    RESULT["log"].append(traceback.format_exc())
    print("BAKE_ERROR " + RESULT["error"])
    print(traceback.format_exc())
finally:
    target = None
    try:
        target = arg_job().get("out")
    except Exception:
        pass
    if target:
        try:
            with open(target + ".result.json", "w", encoding="utf-8") as f:
                json.dump(RESULT, f, ensure_ascii=False, indent=1)
        except Exception:
            pass
    print("BAKE_END")


