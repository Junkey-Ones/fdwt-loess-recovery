"""将 Gemini 样式表中的渐变、圆角和尺寸映射到 ttk 原生控件。"""
import tkinter as tk


def rgb(color):
    """将 CSS 十六进制颜色转换为三个通道。"""
    return tuple(int(color[index:index + 2], 16) for index in (1, 3, 5))


def gradient(start, end, position):
    """计算渐变上的颜色。"""
    channels = [round(a + (b - a) * position) for a, b in zip(rgb(start), rgb(end))]
    return "#{:02x}{:02x}{:02x}".format(*channels)


def surface(root, width, height, top, bottom, outline, radius=6):
    """绘制供 ttk 拉伸的原生九宫格底图。"""
    bitmap = tk.PhotoImage(master=root, width=width, height=height)
    for y in range(height):
        dy = max(radius - y - .5, y + .5 - (height - radius), 0)
        inset = round(radius - (radius * radius - dy * dy) ** .5)
        body = gradient(top, bottom, y / (height - 1))
        count = width - 2 * inset
        row = [outline] * count if y in (0, height - 1) else [outline, *([body] * (count - 2)), outline]
        bitmap.put("{" + " ".join(row) + "}", to=(inset, y))
    return bitmap


def apply_gemini_style(root, style):
    """保留 ttk 的交互状态，使用 HTML 原稿的按钮视觉规范。"""
    groups = {
        "Secondary": (146, 42, "#f2f6fc", "#dce5f2", "#b4c4da", "#162c49", "#f8fbff", "#e4ecf8"),
        "Small": (0, 36, "#f4f7fc", "#dfe7f3", "#b6c5da", "#162c49", "#ffffff", "#e7eef8"),
        "Preview": (122, 42, "#f1f6ff", "#dde9fb", "#a7c2e8", "#195bb5", "#f8fbff", "#e5effd"),
        "Primary": (184, 42, "#2575dc", "#1559b7", "#124b9c", "#ffffff", "#2e7fe6", "#1962c5"),
        "Compact": (152, 42, "#2575dc", "#1559b7", "#124b9c", "#ffffff", "#2e7fe6", "#1962c5"),
        "Stop": (160, 42, "#e14950", "#c42b33", "#a82027", "#ffffff", "#ea545b", "#cf323a"),
    }
    images = []
    for name, (width, height, top, bottom, edge, foreground, hover_top, hover_bottom) in groups.items():
        variants = [
            surface(root, max(36, width), height, a, b, border)
            for a, b, border in (
                (top, bottom, edge), (hover_top, hover_bottom, edge),
                (bottom, bottom, edge), ("#eff3f9", "#e4ebf5", "#c7d3e4"),
                (top, bottom, "#2575dc"),
            )
        ]
        images.extend(variants)
        default, hover, pressed, disabled, focus = variants
        element = f"gemini.{name}.surface"
        style.element_create(element, "image", default, ("disabled", disabled),
                             ("pressed", pressed), ("focus", focus), ("active", hover), border=8, sticky="nsew")
        key = f"{name}.TButton"
        style.layout(key, [(element, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": ""})]})
        ]})])
        style.configure(key, font=("Microsoft YaHei UI", -(14 if name == "Small" else 15)),
                        foreground=foreground, padding=(20, 6), anchor="center")
        style.map(key, foreground=[("disabled", "#6b7d94")])
    style.configure("TCombobox", padding=(10, 7), fieldbackground="white",
                    bordercolor="#b5c5db", foreground="#162c49", arrowsize=12)
    style.map("TCombobox", fieldbackground=[("readonly", "#ffffff"), ("disabled", "#eff3f9")],
              bordercolor=[("focus", "#2575dc")])
    style.configure("TEntry", padding=(10, 7), fieldbackground="white",
                    bordercolor="#b5c5db", foreground="#162c49")
    style.map("TEntry", bordercolor=[("focus", "#2575dc")])
    module_images = [
        surface(root, 36, 38, top, bottom, edge)
        for top, bottom, edge in (
            ("#f3f6fc", "#dce5f2", "#b7c6dc"),
            ("#2472d8", "#1657b3", "#124796"),
            ("#f8faff", "#e4ecf8", "#9cb2cf"),
            ("#eff3f9", "#e4ebf5", "#c7d3e4"),
        )
    ]
    images.extend(module_images)
    normal, selected, hover, disabled = module_images
    style.element_create("gemini.module.surface", "image", normal, ("disabled", disabled),
                         ("selected", selected), ("active", hover), ("focus", hover),
                         border=8, sticky="nsew")
    style.layout("Module.TCheckbutton", [
        ("gemini.module.surface", {"sticky": "nsew", "children": [("Checkbutton.label", {"sticky": ""})]})
    ])
    style.configure("Module.TCheckbutton", font=("Microsoft YaHei UI", -14), foreground="#162c49")
    style.map("Module.TCheckbutton", foreground=[("disabled", "#657691"), ("selected", "white")])
    return images
