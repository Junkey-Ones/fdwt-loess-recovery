"""桌面运行向导：复用统一调度、冻结校验及运行进度（PyWebView 1:1 无边框高精原生桌面版 + Tk 兼容回退）。"""
import argparse
import ctypes
from datetime import date
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

try:
    import webview
except ImportError:
    webview = None

from .terminal_panel import WizardBack, WizardPanel
from .progress import LABELS, RunProgress, duration
from .desktop_worker import execute
from .desktop_theme import apply_gemini_style


# ==============================================================================
# 1:1 复刻 HTML5 / CSS3 / SVG 无边框桌面界面模板（Edge WebView2 硬件加速渲染）
# ==============================================================================

DESKTOP_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>骤旱科学分析启动器</title>
<style>
  :root {
    --bg-page: #e8f0fa;
    --bg-card: #f8fbff;
    --bg-card-tint: #eaf2fc;
    --bg-footer: #eaf2fc;
    --border-card: #cfdced;
    --border-divider: #dbe5f2;
    --border-input: #b5c5db;
    --border-focus: #2575dc;
    --text-primary: #0d274b;
    --text-body: #162c49;
    --text-muted: #52647d;
    --accent-blue: #1f6bd1;
    --accent-blue-dark: #1559b7;
    --green-ok: #3f8f43;
    --green-text: #1b833b;
  }

  * {
    box-sizing: border-box;
    margin: 0;
    padding: 0;
    user-select: none;
    -webkit-user-select: none;
  }

  input, select, .console-box, .path-text {
    user-select: text;
    -webkit-user-select: text;
  }

  html, body {
    width: 100%;
    height: 100%;
    overflow: hidden;
    background: var(--bg-page);
    color: var(--text-body);
    font-family: "Microsoft YaHei UI", "Segoe UI", -apple-system, BlinkMacSystemFont, sans-serif;
    font-size: 14px;
    line-height: 1.45;
    -webkit-font-smoothing: antialiased;
  }

  .app-shell {
    display: flex;
    flex-direction: column;
    width: 100%;
    height: 100%;
    background: var(--bg-page);
    border: 1px solid #b8cae2;
  }

  /* ==================== 顶部深蓝抽象流体曲线横幅（集成可拖拽区与窗口控制按钮） ==================== */
  .banner {
    position: relative;
    height: 118px;
    flex-shrink: 0;
    background: linear-gradient(105deg, #092147 0%, #10356b 45%, #174c90 78%, #0e2e5e 100%);
    overflow: hidden;
  }

  .banner-drag-region {
    position: absolute;
    inset: 0;
    z-index: 1;
  }

  .banner-svg {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    pointer-events: none;
  }

  .banner-sphere {
    opacity: 0;
    transition: opacity 0.25s ease;
  }

  body.page-2 .banner-sphere {
    opacity: 1;
  }

  /* 右上角原生风格窗口控制按钮（最小化 / 最大化还原 / 关闭） */
  .window-controls {
    position: absolute;
    top: 0;
    right: 0;
    z-index: 20;
    display: flex;
    align-items: stretch;
    height: 34px;
  }

  .win-btn {
    width: 46px;
    height: 34px;
    border: none;
    background: transparent;
    color: rgba(235, 244, 255, 0.9);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    outline: none;
    transition: background-color 0.14s ease, color 0.14s ease;
  }

  .win-btn:hover {
    background-color: rgba(255, 255, 255, 0.14);
    color: #ffffff;
  }

  .win-btn:active {
    background-color: rgba(255, 255, 255, 0.22);
  }

  .win-btn.close:hover {
    background-color: #e81123;
    color: #ffffff;
  }

  .win-btn.close:active {
    background-color: #c50f1f;
    color: #ffffff;
  }

  .banner-content {
    position: relative;
    z-index: 2;
    padding: 22px 32px 0 32px;
    pointer-events: none;
  }

  .banner-title-row {
    display: flex;
    align-items: baseline;
    gap: 12px;
  }

  .banner-title {
    font-size: 24px;
    font-weight: 700;
    color: #ffffff;
    letter-spacing: 0.6px;
    line-height: 1.25;
    text-shadow: 0 1px 3px rgba(4, 15, 34, 0.35);
  }

  .banner-author {
    font-size: 13.5px;
    font-weight: 500;
    color: #bfd6f7;
    letter-spacing: 0.4px;
  }

  .banner-subtitle {
    margin-top: 7px;
    font-size: 13.5px;
    color: #cadbf3;
    letter-spacing: 0.3px;
  }

  /* ==================== 主工作区（圆角上叠横幅 8px） ==================== */
  .workspace {
    position: relative;
    z-index: 3;
    flex: 1;
    min-height: 0;
    margin-top: -8px;
    border-radius: 10px 10px 0 0;
    background: var(--bg-page);
    padding: 18px 24px 14px 24px;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }

  .page {
    display: none;
    flex-direction: column;
    flex: 1;
    min-height: 0;
  }

  .page.active {
    display: flex;
  }

  /* 无标题栏窗口使用透明边缘进行系统级缩放。 */
  .resize-edge { position: fixed; z-index: 9999; touch-action: none; }
  .resize-n, .resize-s { left: 10px; right: 10px; height: 6px; cursor: ns-resize; }
  .resize-n { top: 0; } .resize-s { bottom: 0; }
  .resize-w, .resize-e { top: 10px; bottom: 10px; width: 6px; cursor: ew-resize; }
  .resize-w { left: 0; } .resize-e { right: 0; }
  .resize-nw, .resize-ne, .resize-sw, .resize-se { width: 10px; height: 10px; }
  .resize-nw { top: 0; left: 0; cursor: nwse-resize; }
  .resize-ne { top: 0; right: 0; cursor: nesw-resize; }
  .resize-sw { bottom: 0; left: 0; cursor: nesw-resize; }
  .resize-se { bottom: 0; right: 0; cursor: nwse-resize; }
  .workspace { overflow-y: auto; }
  .grid-two, .grid-run { min-height: 470px; }

  /* ==================== 页面章节标题行 ==================== */
  .section-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 14px;
    flex-shrink: 0;
  }

  .section-title-group {
    display: flex;
    align-items: center;
    gap: 10px;
  }

  .section-pill {
    width: 4px;
    height: 20px;
    border-radius: 2px;
    background: linear-gradient(180deg, #2b83e8 0%, #175ec2 100%);
    flex-shrink: 0;
  }

  .section-title {
    font-size: 20px;
    font-weight: 700;
    color: var(--text-primary);
    letter-spacing: 0.2px;
  }

  .section-right-meta {
    font-size: 13.5px;
    color: var(--text-muted);
    font-weight: 500;
  }

  /* ==================== 双栏卡片网格 ==================== */
  .grid-two {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 16px;
    flex: 1;
    min-height: 0;
  }

  .grid-run {
    display: grid;
    grid-template-columns: minmax(0, 0.94fr) minmax(0, 1.06fr);
    gap: 16px;
    flex: 1;
    min-height: 0;
  }

  .stack-col {
    display: flex;
    flex-direction: column;
    gap: 14px;
    min-height: 0;
    min-width: 0;
  }

  @media (max-width: 760px) {
    .grid-two, .grid-run { grid-template-columns: minmax(0, 1fr); }
    .grid-run { min-height: 720px; }
  }

  /* ==================== 现代圆角卡片 ==================== */
  .card {
    background: var(--bg-card);
    border: 1px solid var(--border-card);
    border-radius: 10px;
    box-shadow: 0 2px 8px rgba(13, 39, 75, 0.05), 0 1px 2px rgba(13, 39, 75, 0.03);
    display: flex;
    flex-direction: column;
    min-height: 0;
    min-width: 0;
    overflow: hidden;
  }

  .card-header {
    padding: 12px 18px;
    border-bottom: 1px solid var(--border-divider);
    display: flex;
    align-items: center;
    gap: 10px;
    flex-shrink: 0;
  }

  .card-header.tinted {
    background: var(--bg-card-tint);
    border-bottom-color: #d3e0f1;
    padding: 10px 16px;
  }

  .card-header-icon {
    width: 18px;
    height: 18px;
    color: #185bb5;
    flex-shrink: 0;
  }

  .icon-badge {
    width: 30px;
    height: 30px;
    border-radius: 50%;
    background: #d7e7fb;
    border: 1px solid #bfd7f6;
    display: flex;
    align-items: center;
    justify-content: center;
    color: #185bb5;
    flex-shrink: 0;
  }

  .card-title {
    font-size: 16px;
    font-weight: 700;
    color: var(--text-primary);
  }

  .card-body {
    padding: 14px 18px 16px 18px;
    display: flex;
    flex-direction: column;
    flex: 1;
    min-height: 0;
  }

  /* ==================== 表单控件 ==================== */
  .field-group {
    margin-bottom: 14px;
  }

  .field-group:last-child {
    margin-bottom: 0;
  }

  .field-label {
    display: flex;
    align-items: baseline;
    gap: 6px;
    font-size: 14px;
    font-weight: 500;
    color: var(--text-body);
    margin-bottom: 6px;
  }

  .field-label-hint {
    font-size: 12.5px;
    font-weight: 400;
    color: var(--text-muted);
  }

  .input-wrap {
    position: relative;
    display: flex;
    align-items: center;
    width: 100%;
    height: 36px;
    background: #ffffff;
    border: 1px solid var(--border-input);
    border-radius: 6px;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
  }

  .input-wrap:hover {
    border-color: #8fa9c9;
  }

  .input-wrap:focus-within {
    border-color: var(--border-focus);
    box-shadow: 0 0 0 3px rgba(37, 117, 220, 0.14);
  }

  .text-input {
    width: 100%;
    height: 100%;
    border: none;
    outline: none;
    background: transparent;
    padding: 0 36px 0 11px;
    font-family: inherit;
    font-size: 14px;
    color: var(--text-body);
  }

  .calendar-btn {
    position: absolute;
    right: 4px;
    width: 28px;
    height: 28px;
    border: none;
    border-radius: 5px;
    background: transparent;
    color: #334155;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: background 0.15s ease, color 0.15s ease;
  }

  .calendar-btn:hover {
    background: #eef4fc;
    color: #185bb5;
  }

  #input-alias { min-width: 0; padding-right: 66px; }
  #select-existing-alias {
    position: absolute;
    right: 35px;
    width: 28px;
    height: 28px;
    border: 0;
    border-radius: 5px;
    background: transparent;
    color: #334155;
    font-size: 0;
    cursor: pointer;
  }
  #select-existing-alias option { color: #162c49; background: white; font-size: 14px; }
  #select-existing-alias:hover { background: #eef4fc; }
  #select-existing-alias:disabled { opacity: .35; cursor: default; }

  .select-wrap {
    position: relative;
    width: 100%;
    height: 36px;
  }

  .custom-select {
    appearance: none;
    -webkit-appearance: none;
    width: 100%;
    height: 36px;
    padding: 0 32px 0 11px;
    background-color: #ffffff;
    border: 1px solid var(--border-input);
    border-radius: 6px;
    font-family: inherit;
    font-size: 14px;
    color: var(--text-body);
    cursor: pointer;
    outline: none;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
  }

  .custom-select:hover {
    border-color: #8fa9c9;
  }

  .custom-select:focus {
    border-color: var(--border-focus);
    box-shadow: 0 0 0 3px rgba(37, 117, 220, 0.14);
  }

  .select-arrow {
    position: absolute;
    right: 11px;
    top: 50%;
    transform: translateY(-50%);
    pointer-events: none;
    color: #2c3e55;
  }

  .dual-select-row {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
  }

  /* ==================== 指定模块 5x2 胶囊网格 ==================== */
  .module-grid {
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 8px;
  }

  .mod-btn {
    height: 36px;
    border-radius: 6px;
    border: 1px solid #b7c6dc;
    background: linear-gradient(180deg, #f4f7fc 0%, #dce5f2 100%);
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.85);
    color: var(--text-body);
    font-family: inherit;
    font-size: 14px;
    font-weight: 500;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    cursor: pointer;
    transition: all 0.14s ease;
  }

  .mod-btn:hover {
    border-color: #96aecf;
    background: linear-gradient(180deg, #ffffff 0%, #e4ecf8 100%);
  }

  .mod-btn.active {
    border-color: #124796;
    background: linear-gradient(180deg, #2575dc 0%, #1559b7 100%);
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.28), 0 1px 3px rgba(21, 89, 183, 0.25);
    color: #ffffff;
    font-weight: 600;
  }

  .mod-btn .check-icon {
    display: none;
  }

  .mod-btn.active .check-icon {
    display: inline-block;
  }

  .helper-text {
    font-size: 13px;
    color: #334155;
    margin-top: 8px;
    line-height: 1.45;
  }

  /* ==================== 资源档位详情组合框 ==================== */
  .sub-heading {
    font-size: 15px;
    font-weight: 700;
    color: var(--text-primary);
    padding-bottom: 8px;
    margin-top: 2px;
    margin-bottom: 12px;
    border-bottom: 1px solid var(--border-divider);
  }

  .metrics-grid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 12px;
    margin-bottom: 14px;
  }

  .metric-label {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 13.5px;
    color: var(--text-body);
    margin-bottom: 6px;
  }

  .metric-label svg {
    color: #1b61c2;
    flex-shrink: 0;
  }

  .addon-input {
    display: flex;
    align-items: stretch;
    height: 35px;
    border: 1px solid var(--border-input);
    border-radius: 6px;
    background: #ffffff;
    overflow: hidden;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
  }

  .addon-input:focus-within {
    border-color: var(--border-focus);
    box-shadow: 0 0 0 3px rgba(37, 117, 220, 0.14);
  }

  .addon-prefix {
    width: 34px;
    background: #eef3fa;
    border-right: 1px solid #cfdced;
    display: flex;
    align-items: center;
    justify-content: center;
    color: #29466b;
    flex-shrink: 0;
  }

  .addon-field {
    width: 100%;
    min-width: 0;
    border: none;
    outline: none;
    padding: 0 9px;
    font-family: inherit;
    font-size: 14px;
    color: var(--text-body);
    background: transparent;
  }

  .info-note {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    font-size: 13px;
    color: #334155;
    line-height: 1.5;
    margin-top: auto;
  }

  .info-note svg {
    margin-top: 2px;
    color: #334155;
    flex-shrink: 0;
  }

  /* ==================== 页面 02：配置核对、硬件资源、路径与日志 ==================== */
  .check-list {
    display: flex;
    flex-direction: column;
  }

  .check-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 10px 2px;
    border-bottom: 1px solid #e2eaf4;
    font-size: 14px;
    color: var(--text-body);
  }

  .check-row:last-child {
    border-bottom: none;
  }

  .status-dot-ok {
    width: 21px;
    height: 21px;
    border-radius: 50%;
    background: var(--green-ok);
    color: #ffffff;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }

  .status-dot-pending {
    width: 20px;
    height: 20px;
    border-radius: 50%;
    border: 2px solid #8a9bb2;
    flex-shrink: 0;
  }

  .hw-grid {
    display: grid;
    grid-template-columns: 1fr 1px 1fr;
    align-items: center;
    gap: 16px;
    padding: 6px 4px;
  }

  .hw-divider {
    width: 1px;
    height: 44px;
    background: var(--border-divider);
  }

  .hw-item {
    display: flex;
    align-items: center;
    gap: 12px;
  }

  .hw-icon {
    color: #185bb5;
    flex-shrink: 0;
  }

  .hw-name {
    font-size: 15px;
    font-weight: 700;
    color: var(--text-primary);
  }

  .hw-val {
    font-size: 13px;
    color: #334155;
    margin-top: 2px;
  }

  .path-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 2px;
  }

  .path-row + .path-row {
    border-top: 1px solid #e2eaf4;
  }

  .path-left {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    min-width: 0;
    flex: 1;
  }

  .path-folder-icon {
    color: #185bb5;
    margin-top: 2px;
    flex-shrink: 0;
  }

  .path-title {
    font-size: 14.5px;
    font-weight: 700;
    color: var(--text-primary);
  }

  .path-text {
    font-size: 13px;
    color: #334155;
    margin-top: 3px;
    word-break: break-all;
  }

  .copy-btn {
    width: 32px;
    height: 32px;
    border-radius: 6px;
    border: 1px solid transparent;
    background: transparent;
    color: #29466b;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    flex-shrink: 0;
    transition: all 0.14s ease;
  }

  .copy-btn:hover {
    background: #e8f0fb;
    border-color: #c6d7ee;
    color: #185bb5;
  }

  .freeze-alert {
    margin-top: 10px;
    padding: 9px 14px;
    border-radius: 7px;
    background: #fef7e6;
    border: 1px solid #f3d79b;
    color: #7c4a03;
    font-size: 13px;
    display: none;
    align-items: center;
    gap: 8px;
    flex-shrink: 0;
  }

  .freeze-alert.visible {
    display: flex;
  }

  /* ==================== 页面 03：运行状态监控 ==================== */
  .progress-header {
    display: flex;
    align-items: center;
    gap: 18px;
    margin-bottom: 4px;
    flex-shrink: 0;
  }

  .progress-track {
    flex: 1;
    height: 15px;
    border-radius: 999px;
    background: #cedaed;
    overflow: hidden;
    box-shadow: inset 0 1px 2px rgba(13, 39, 75, 0.1);
  }

  .progress-fill {
    height: 100%;
    width: 0%;
    border-radius: 999px;
    background: linear-gradient(90deg, #1b65c8 0%, #2b86e9 65%, #3d98f7 100%);
    transition: width 0.3s ease;
  }

  .progress-fill.indeterminate {
    width: 32% !important;
    animation: slideIndeterminate 1.5s infinite ease-in-out;
  }

  @keyframes slideIndeterminate {
    0% { transform: translateX(-60%); }
    50% { transform: translateX(220%); }
    100% { transform: translateX(-60%); }
  }

  .progress-stat {
    text-align: center;
    min-width: 58px;
    flex-shrink: 0;
  }

  .progress-pct {
    font-size: 22px;
    font-weight: 700;
    color: #1861c3;
    line-height: 1.1;
  }

  .progress-sub {
    font-size: 13px;
    color: #334155;
    margin-top: 2px;
  }

  .timing-line {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 13px;
    color: #334155;
    margin-bottom: 14px;
    flex-shrink: 0;
  }

  .mod-status-list {
    flex: 1;
    overflow-y: auto;
    padding-right: 2px;
  }

  .mod-status-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    height: 36px;
    padding: 0 4px;
    border-bottom: 1px solid #e3ebf5;
    font-size: 14px;
  }

  .mod-status-row:last-child {
    border-bottom: none;
  }

  .mod-status-left, .mod-status-right {
    display: flex;
    align-items: center;
    gap: 14px;
  }

  .mod-status-right {
    gap: 8px;
  }

  .mod-code {
    min-width: 28px;
    color: var(--text-primary);
    font-weight: 500;
  }

  .mod-code.running {
    font-weight: 700;
  }

  .st-passed { color: var(--green-text); }
  .st-running { color: #1867d2; }
  .st-waiting { color: #475569; }
  .st-failed { color: #dc2626; }
  .st-interrupted { color: #b45309; }

  .spinner-svg {
    animation: spin360 1.1s linear infinite;
  }

  @keyframes spin360 {
    from { transform: rotate(0deg); }
    to { transform: rotate(360deg); }
  }

  .step-live-line {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 14px;
    color: var(--text-body);
    margin-bottom: 10px;
    flex-shrink: 0;
    min-width: 0;
    width: 100%;
    height: 20px;
  }

  .step-live-line svg {
    flex: 0 0 16px;
  }

  #live-state-text {
    display: block;
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .step-box {
    flex: 1;
    min-height: 0;
    background: #cfe0f7;
    border: 1px solid #b6cde9;
    border-radius: 6px;
    padding: 8px 12px;
    overflow-y: auto;
    font-size: 13px;
    color: #0f294a;
    line-height: 1.65;
  }

  .console-box {
    flex: 1;
    min-height: 0;
    background: #f8fafd;
    border: 1px solid #c5d4e8;
    border-radius: 6px;
    padding: 8px 10px;
    overflow-y: auto;
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 12px;
    line-height: 1.6;
    color: #1e293b;
  }

  .log-line {
    white-space: pre-wrap;
    word-break: break-all;
  }

  .lvl-INFO { color: #2563eb; font-weight: 600; }
  .lvl-WARN { color: #d97706; font-weight: 600; }
  .lvl-ERROR { color: #dc2626; font-weight: 600; }

  /* ==================== 底部通栏操作区 ==================== */
  .footer-bar {
    flex-shrink: 0;
    background: var(--bg-footer);
    border-top: 1px solid #d1deef;
    box-shadow: inset 0 1px 0 #ffffff;
    padding: 13px 24px;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }

  .footer-right-group {
    display: flex;
    align-items: center;
    gap: 12px;
  }

  .btn {
    height: 40px;
    padding: 0 22px;
    border-radius: 6px;
    font-family: inherit;
    font-size: 14.5px;
    font-weight: 500;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 10px;
    cursor: pointer;
    transition: all 0.14s ease;
    outline: none;
  }

  .btn:disabled {
    opacity: 0.52;
    cursor: not-allowed;
    pointer-events: none;
  }

  .btn-small {
    height: 34px;
    padding: 0 16px;
    font-size: 13.5px;
    border: 1px solid #b6c5da;
    background: linear-gradient(180deg, #f5f8fd 0%, #dfe7f3 100%);
    box-shadow: inset 0 1px 0 #ffffff;
    color: var(--text-body);
  }

  .btn-small:hover {
    border-color: #93accb;
    background: linear-gradient(180deg, #ffffff 0%, #e7eef8 100%);
  }

  .btn-secondary {
    min-width: 140px;
    border: 1px solid #b4c4da;
    background: linear-gradient(180deg, #f3f7fc 0%, #dce5f2 100%);
    box-shadow: inset 0 1px 0 #ffffff;
    color: var(--text-body);
  }

  .btn-secondary:hover {
    border-color: #91aac9;
    background: linear-gradient(180deg, #ffffff 0%, #e4ecf8 100%);
  }

  .btn-outline-blue {
    min-width: 120px;
    border: 1px solid #a7c2e8;
    background: linear-gradient(180deg, #f2f7ff 0%, #dde9fb 100%);
    box-shadow: inset 0 1px 0 #ffffff;
    color: #195bb5;
  }

  .btn-outline-blue:hover {
    border-color: #7ea6de;
    background: linear-gradient(180deg, #ffffff 0%, #e5effd 100%);
  }

  .btn-primary {
    min-width: 168px;
    border: 1px solid #124b9c;
    background: linear-gradient(180deg, #2575dc 0%, #1559b7 100%);
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.3), 0 2px 6px rgba(21, 89, 183, 0.25);
    color: #ffffff;
    font-weight: 600;
  }

  .btn-primary:hover {
    background: linear-gradient(180deg, #2e7fe6 0%, #1962c5 100%);
  }

  .btn-danger {
    min-width: 156px;
    border: 1px solid #a82027;
    background: linear-gradient(180deg, #e14950 0%, #c42b33 100%);
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.28), 0 2px 6px rgba(196, 43, 51, 0.25);
    color: #ffffff;
    font-weight: 600;
  }

  .btn-danger:hover {
    background: linear-gradient(180deg, #ea545b 0%, #cf323a 100%);
  }

  /* ==================== 轻提示与精致内嵌弹窗 ==================== */
  .toast {
    position: fixed;
    left: 50%;
    bottom: 78px;
    transform: translateX(-50%) translateY(10px);
    background: rgba(13, 39, 75, 0.92);
    color: #ffffff;
    padding: 8px 18px;
    border-radius: 999px;
    font-size: 13px;
    box-shadow: 0 6px 20px rgba(9, 25, 52, 0.25);
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.2s ease, transform 0.2s ease;
    z-index: 999;
  }

  .toast.show {
    opacity: 1;
    transform: translateX(-50%) translateY(0);
  }

  .modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(9, 24, 48, 0.42);
    display: none;
    align-items: center;
    justify-content: center;
    z-index: 900;
  }

  .modal-backdrop.open {
    display: flex;
  }

  .modal-box {
    width: 440px;
    max-width: 90vw;
    background: #f8fbff;
    border: 1px solid #cfdced;
    border-radius: 10px;
    box-shadow: 0 14px 36px rgba(9, 24, 48, 0.28);
    overflow: hidden;
  }

  .modal-head {
    padding: 12px 18px;
    background: #eaf2fc;
    border-bottom: 1px solid #d3e0f1;
    font-size: 15.5px;
    font-weight: 700;
    color: var(--text-primary);
  }

  .modal-body {
    padding: 16px 18px;
    font-size: 14px;
    color: var(--text-body);
    line-height: 1.55;
    white-space: pre-wrap;
  }

  .modal-foot {
    padding: 10px 18px;
    background: #eef4fc;
    border-top: 1px solid #dbe5f2;
    display: flex;
    justify-content: flex-end;
    gap: 10px;
  }

  ::-webkit-scrollbar {
    width: 6px;
    height: 6px;
  }
  ::-webkit-scrollbar-track {
    background: transparent;
  }
  ::-webkit-scrollbar-thumb {
    background: #b8c9e0;
    border-radius: 3px;
  }
  ::-webkit-scrollbar-thumb:hover {
    background: #94accb;
  }
</style>
</head>
<body class="page-1">
<div class="app-shell">
  <!-- 顶部深蓝抽象流体曲线横幅（无原生标题栏，集成拖拽与右上角窗口三键） -->
  <header class="banner">
    <div class="banner-drag-region pywebview-drag-region" id="banner-drag-area" title="按住拖动窗口，双击切换最大化"></div>

    <div class="window-controls">
      <button type="button" class="win-btn" id="win-minimize" title="最小化">
        <svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.3">
          <line x1="1" y1="6" x2="11" y2="6"></line>
        </svg>
      </button>
      <button type="button" class="win-btn" id="win-maximize" title="最大化 / 还原">
        <svg id="icon-maximize" width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.3">
          <rect x="1.5" y="1.5" width="9" height="9" rx="1"></rect>
        </svg>
      </button>
      <button type="button" class="win-btn close" id="win-close" title="关闭">
        <svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round">
          <line x1="2" y1="2" x2="10" y2="10"></line>
          <line x1="10" y1="2" x2="2" y2="10"></line>
        </svg>
      </button>
    </div>

    <svg class="banner-svg" viewBox="0 0 1080 118" preserveAspectRatio="none">
      <defs>
        <radialGradient id="glowGrad" cx="78%" cy="42%" r="36%">
          <stop offset="0%" stop-color="#3a82df" stop-opacity="0.34" />
          <stop offset="60%" stop-color="#1b54a3" stop-opacity="0.14" />
          <stop offset="100%" stop-color="#0b264e" stop-opacity="0" />
        </radialGradient>
        <linearGradient id="waveStroke" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stop-color="#5d96dc" stop-opacity="0.06" />
          <stop offset="45%" stop-color="#7ab2f5" stop-opacity="0.36" />
          <stop offset="100%" stop-color="#9cc6fa" stop-opacity="0.48" />
        </linearGradient>
        <radialGradient id="sphereGrad" cx="36%" cy="32%" r="68%">
          <stop offset="0%" stop-color="#5a98e8" />
          <stop offset="55%" stop-color="#1f5396" />
          <stop offset="100%" stop-color="#0c264f" />
        </radialGradient>
      </defs>
      <rect x="0" y="0" width="1080" height="118" fill="url(#glowGrad)" />
      <g fill="none" stroke="url(#waveStroke)" stroke-width="1.15">
        <path d="M 410,118 C 520,30 650,8 785,48 C 895,80 985,54 1080,10" />
        <path d="M 435,118 C 545,38 670,16 800,55 C 905,86 995,61 1080,20" />
        <path d="M 460,118 C 570,46 690,24 815,62 C 915,92 1005,68 1080,30" />
        <path d="M 485,118 C 595,54 710,32 830,69 C 925,98 1015,75 1080,40" />
        <path d="M 510,118 C 620,62 730,40 845,76 C 935,104 1025,82 1080,50" />
        <path d="M 535,118 C 645,70 750,48 860,83 C 945,110 1035,89 1080,60" />
        <path d="M 560,118 C 670,78 770,56 875,90 C 955,115 1045,96 1080,70" />
        <path d="M 585,118 C 695,86 790,64 890,96 C 965,118 1055,102 1080,80" />
        <path d="M 610,118 C 720,94 810,72 905,102 C 975,120 1065,108 1080,90" />
        <path d="M 635,118 C 745,102 830,80 920,108 C 985,122 1072,113 1080,99" />
      </g>
      <circle class="banner-sphere" cx="892" cy="91" r="20" fill="url(#sphereGrad)" />
    </svg>

    <div class="banner-content">
      <div class="banner-title-row">
        <span class="banner-title">骤旱科学分析启动器</span>
        <span class="banner-author">By Junkey</span>
      </div>
      <div class="banner-subtitle">深层土壤水土分析 &nbsp;/&nbsp; 运行管理</div>
    </div>
  </header>

  <!-- ==================== 页面 01：01 运行设置 ==================== -->
  <main class="workspace">
    <section id="page-1" class="page active">
      <div class="section-header">
        <div class="section-title-group">
          <span class="section-pill"></span>
          <h1 class="section-title">01 &nbsp;运行设置</h1>
        </div>
        <button type="button" class="btn btn-small" id="btn-mx">MX &nbsp;清理分析</button>
      </div>

      <div class="grid-two">
        <!-- 左卡片：运行范围 -->
        <div class="card">
          <div class="card-header">
            <span class="card-title">运行范围</span>
          </div>
          <div class="card-body">
            <div class="field-group">
              <label class="field-label" for="input-alias">运行别名</label>
              <div class="input-wrap">
                <input id="input-alias" class="text-input" type="text" autocomplete="off" />
                <select id="select-existing-alias" title="选择已有运行别名" aria-label="选择已有运行别名">
                  <option value="">选择已有运行别名</option>
                </select>
                <button type="button" class="calendar-btn" id="btn-reset-date" title="重置为今日日期前缀">
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                    <rect x="3" y="4" width="18" height="18" rx="2" ry="2"></rect>
                    <line x1="16" y1="2" x2="16" y2="6"></line>
                    <line x1="8" y1="2" x2="8" y2="6"></line>
                    <line x1="3" y1="10" x2="21" y2="10"></line>
                    <circle cx="8" cy="14" r="1" fill="currentColor"></circle>
                    <circle cx="12" cy="14" r="1" fill="currentColor"></circle>
                    <circle cx="16" cy="14" r="1" fill="currentColor"></circle>
                    <circle cx="8" cy="18" r="1" fill="currentColor"></circle>
                    <circle cx="12" cy="18" r="1" fill="currentColor"></circle>
                  </svg>
                </button>
              </div>
            </div>

            <div class="field-group">
              <div class="field-label">
                <span>指定模块</span>
                <span class="field-label-hint">（仅选择上方“指定模块”时生效）</span>
              </div>
              <div class="module-grid" id="module-grid"></div>
            </div>

            <div class="field-group">
              <label class="field-label" for="select-source">前置数据来源</label>
              <div class="select-wrap">
                <select id="select-source" class="custom-select"></select>
                <svg class="select-arrow" width="12" height="12" viewBox="0 0 12 12" fill="currentColor">
                  <path d="M2.2 4.2L6 8.2L9.8 4.2H2.2Z" />
                </svg>
              </div>
            </div>

            <div class="field-group">
              <label class="field-label" for="select-through">连续复用至</label>
              <div class="select-wrap">
                <select id="select-through" class="custom-select"></select>
                <svg class="select-arrow" width="12" height="12" viewBox="0 0 12 12" fill="currentColor">
                  <path d="M2.2 4.2L6 8.2L9.8 4.2H2.2Z" />
                </svg>
              </div>
              <div class="helper-text" id="source-hint">不继承时使用当前别名的冻结记录。</div>
            </div>
          </div>
        </div>

        <!-- 右卡片：分析方案 -->
        <div class="card">
          <div class="card-header">
            <span class="card-title">分析方案</span>
          </div>
          <div class="card-body">
            <div class="field-group">
              <label class="field-label" for="select-variant">分析方案</label>
              <div class="select-wrap">
                <select id="select-variant" class="custom-select"></select>
                <svg class="select-arrow" width="12" height="12" viewBox="0 0 12 12" fill="currentColor">
                  <path d="M2.2 4.2L6 8.2L9.8 4.2H2.2Z" />
                </svg>
              </div>
            </div>

            <div class="field-group">
              <label class="field-label" for="select-area">研究区</label>
              <div class="select-wrap">
                <select id="select-area" class="custom-select"></select>
                <svg class="select-arrow" width="12" height="12" viewBox="0 0 12 12" fill="currentColor">
                  <path d="M2.2 4.2L6 8.2L9.8 4.2H2.2Z" />
                </svg>
              </div>
            </div>

            <div class="field-group">
              <div class="field-label">数据组合</div>
              <div class="dual-select-row">
                <div class="select-wrap">
                  <select id="select-profile" class="custom-select">
                    <option value="auto">资源档位（自动匹配 · auto）</option>
                    <option value="low">低占用 · low</option>
                    <option value="custom">自定义 · custom</option>
                  </select>
                  <svg class="select-arrow" width="12" height="12" viewBox="0 0 12 12" fill="currentColor">
                    <path d="M2.2 4.2L6 8.2L9.8 4.2H2.2Z" />
                  </svg>
                </div>
                <div class="select-wrap">
                  <select id="select-product" class="custom-select"></select>
                  <svg class="select-arrow" width="12" height="12" viewBox="0 0 12 12" fill="currentColor">
                    <path d="M2.2 4.2L6 8.2L9.8 4.2H2.2Z" />
                  </svg>
                </div>
              </div>
            </div>

            <div class="sub-heading">资源档位详情</div>
            <div class="metrics-grid">
              <div>
                <div class="metric-label">
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <rect x="4" y="4" width="16" height="16" rx="2"></rect>
                    <polyline points="8 12 10.5 9.5 13.5 14.5 16 12"></polyline>
                  </svg>
                  <span>进程数</span>
                </div>
                <div class="addon-input">
                  <div class="addon-prefix">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                      <rect x="5" y="5" width="14" height="14" rx="2"></rect>
                      <circle cx="12" cy="12" r="2.5"></circle>
                      <line x1="9" y1="2" x2="9" y2="5"></line><line x1="15" y1="2" x2="15" y2="5"></line>
                      <line x1="9" y1="19" x2="9" y2="22"></line><line x1="15" y1="19" x2="15" y2="22"></line>
                      <line x1="2" y1="9" x2="5" y2="9"></line><line x1="2" y1="15" x2="5" y2="15"></line>
                      <line x1="19" y1="9" x2="22" y2="9"></line><line x1="19" y1="15" x2="22" y2="15"></line>
                    </svg>
                  </div>
                  <input id="input-workers" class="addon-field" type="text" value="4" />
                </div>
              </div>

              <div>
                <div class="metric-label">
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <rect x="2" y="6" width="20" height="10" rx="2"></rect>
                    <line x1="6" y1="16" x2="6" y2="20"></line>
                    <line x1="12" y1="16" x2="12" y2="20"></line>
                    <line x1="18" y1="16" x2="18" y2="20"></line>
                  </svg>
                  <span>内存 GiB</span>
                </div>
                <div class="addon-input">
                  <div class="addon-prefix">
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                      <rect x="2" y="6" width="20" height="11" rx="2"></rect>
                      <line x1="6" y1="17" x2="6" y2="20"></line>
                      <line x1="12" y1="17" x2="12" y2="20"></line>
                      <line x1="18" y1="17" x2="18" y2="20"></line>
                      <text x="12" y="13.5" text-anchor="middle" font-size="6" font-weight="700" stroke="none" fill="currentColor">RAM</text>
                    </svg>
                  </div>
                  <input id="input-memory" class="addon-field" type="text" value="6" />
                </div>
              </div>

              <div>
                <div class="metric-label">
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
                    <polyline points="14 2 14 8 20 8"></polyline>
                  </svg>
                  <span>读盘并发</span>
                </div>
                <div class="addon-input">
                  <div class="addon-prefix">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
                      <polyline points="14 2 14 8 20 8"></polyline>
                      <circle cx="11" cy="14" r="2.5"></circle>
                    </svg>
                  </div>
                  <input id="input-io" class="addon-field" type="text" value="2" />
                </div>
              </div>
            </div>

            <div class="info-note">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <circle cx="12" cy="12" r="10"></circle>
                <line x1="12" y1="16" x2="12" y2="12"></line>
                <line x1="12" y1="8" x2="12.01" y2="8"></line>
              </svg>
              <div>auto 自动匹配本机资源；low 低占用；custom 使用下方上限。<br />科学阈值由冻结配置管理。</div>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- ==================== 页面 02：02 核对与启动 ==================== -->
    <section id="page-2" class="page">
      <div class="section-header">
        <div class="section-title-group">
          <span class="section-pill"></span>
          <h1 class="section-title">02 &nbsp;核对与启动</h1>
        </div>
      </div>

      <div class="grid-two">
        <!-- 左卡片：配置核对 -->
        <div class="card">
          <div class="card-header tinted">
            <div class="icon-badge">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">
                <polygon points="12 2 2 7 12 12 22 7 12 2"></polygon>
                <polyline points="2 12 12 17 22 12"></polyline>
                <polyline points="2 17 12 22 22 17"></polyline>
              </svg>
            </div>
            <span class="card-title">配置核对</span>
          </div>
          <div class="card-body">
            <div class="check-list" id="review-checklist"></div>
          </div>
        </div>

        <!-- 右列：硬件资源 + 路径与日志 -->
        <div class="stack-col">
          <div class="card">
            <div class="card-header tinted">
              <div class="icon-badge">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <rect x="4" y="4" width="16" height="16" rx="2"></rect>
                  <rect x="9" y="9" width="6" height="6"></rect>
                  <line x1="9" y1="1" x2="9" y2="4"></line><line x1="15" y1="1" x2="15" y2="4"></line>
                  <line x1="9" y1="20" x2="9" y2="23"></line><line x1="15" y1="20" x2="15" y2="23"></line>
                  <line x1="20" y1="9" x2="23" y2="9"></line><line x1="20" y1="14" x2="23" y2="14"></line>
                  <line x1="1" y1="9" x2="4" y2="9"></line><line x1="1" y1="14" x2="4" y2="14"></line>
                </svg>
              </div>
              <span class="card-title">硬件资源</span>
            </div>
            <div class="card-body">
              <div class="hw-grid">
                <div class="hw-item">
                  <svg class="hw-icon" width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <rect x="5" y="5" width="14" height="14" rx="2"></rect>
                    <rect x="9" y="9" width="6" height="6"></rect>
                    <line x1="9" y1="2" x2="9" y2="5"></line><line x1="15" y1="2" x2="15" y2="5"></line>
                    <line x1="9" y1="19" x2="9" y2="22"></line><line x1="15" y1="19" x2="15" y2="22"></line>
                    <line x1="2" y1="9" x2="5" y2="9"></line><line x1="2" y1="15" x2="5" y2="15"></line>
                    <line x1="19" y1="9" x2="22" y2="9"></line><line x1="19" y1="15" x2="22" y2="15"></line>
                  </svg>
                  <div>
                    <div class="hw-name">CPU</div>
                    <div class="hw-val" id="hw-cpu">-- 个逻辑处理器</div>
                  </div>
                </div>
                <div class="hw-divider"></div>
                <div class="hw-item">
                  <svg class="hw-icon" width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <rect x="2" y="6" width="20" height="11" rx="2"></rect>
                    <line x1="6" y1="17" x2="6" y2="21"></line>
                    <line x1="10" y1="17" x2="10" y2="21"></line>
                    <line x1="14" y1="17" x2="14" y2="21"></line>
                    <line x1="18" y1="17" x2="18" y2="21"></line>
                    <text x="12" y="13.8" text-anchor="middle" font-size="6.2" font-weight="700" stroke="none" fill="currentColor">RAM</text>
                  </svg>
                  <div>
                    <div class="hw-name">RAM</div>
                    <div class="hw-val" id="hw-ram">物理内存 -- GiB</div>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div class="card">
            <div class="card-header tinted">
              <div class="icon-badge">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path>
                </svg>
              </div>
              <span class="card-title">路径与日志</span>
            </div>
            <div class="card-body">
              <div class="path-row">
                <div class="path-left">
                  <svg class="path-folder-icon" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path>
                  </svg>
                  <div>
                    <div class="path-title">结果输出</div>
                    <div class="path-text" id="path-outputs">--</div>
                  </div>
                </div>
                <button type="button" class="copy-btn" data-copy-target="path-outputs" title="复制结果输出路径">
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <rect x="9" y="9" width="11" height="11" rx="2"></rect>
                    <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
                  </svg>
                </button>
              </div>

              <div class="path-row">
                <div class="path-left">
                  <svg class="path-folder-icon" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path>
                  </svg>
                  <div>
                    <div class="path-title">运行日志</div>
                    <div class="path-text" id="path-logs">--</div>
                  </div>
                </div>
                <button type="button" class="copy-btn" data-copy-target="path-logs" title="复制运行日志路径">
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <rect x="9" y="9" width="11" height="11" rx="2"></rect>
                    <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
                  </svg>
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="freeze-alert" id="freeze-alert">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <circle cx="12" cy="12" r="10"></circle>
          <line x1="12" y1="8" x2="12" y2="12"></line>
          <line x1="12" y1="16" x2="12.01" y2="16"></line>
        </svg>
        <span>此别名尚未冻结，请先单独执行 M0 正式冻结，或选择已有冻结的上游数据来源。</span>
      </div>
    </section>

    <!-- ==================== 页面 03：03 运行状态 ==================== -->
    <section id="page-3" class="page">
      <div class="section-header">
        <div class="section-title-group">
          <span class="section-pill"></span>
          <h1 class="section-title">03 &nbsp;运行状态</h1>
        </div>
        <div class="section-right-meta" id="run-alias-badge">--</div>
      </div>

      <div class="progress-header">
        <div class="progress-track">
          <div class="progress-fill" id="progress-fill"></div>
        </div>
        <div class="progress-stat">
          <div class="progress-pct" id="progress-pct">0%</div>
          <div class="progress-sub" id="progress-sub">完成</div>
        </div>
      </div>

      <div class="timing-line">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <circle cx="12" cy="12" r="10"></circle>
          <polyline points="12 6 12 12 16 14"></polyline>
        </svg>
        <span id="timing-text">已用 0 秒 &nbsp;·&nbsp; 当前步骤剩余 暂无法估算 &nbsp;·&nbsp; 模块剩余 暂无法估算</span>
      </div>

      <div class="grid-run">
        <!-- 左卡片：模块运行状态 -->
        <div class="card">
          <div class="card-header">
            <svg class="card-header-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <rect x="3" y="4" width="18" height="18" rx="2" ry="2"></rect>
              <line x1="16" y1="2" x2="16" y2="6"></line>
              <line x1="8" y1="2" x2="8" y2="6"></line>
              <line x1="3" y1="10" x2="21" y2="10"></line>
            </svg>
            <span class="card-title">模块运行状态</span>
          </div>
          <div class="card-body">
            <div class="mod-status-list" id="mod-status-list"></div>
          </div>
        </div>

        <!-- 右列：当前模块步骤详情 + 完整运行记录 -->
        <div class="stack-col">
          <div class="card" style="flex: 0.44;">
            <div class="card-header">
              <svg class="card-header-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <polygon points="12 2 2 7 12 12 22 7 12 2"></polygon>
                <polyline points="2 12 12 17 22 12"></polyline>
                <polyline points="2 17 12 22 22 17"></polyline>
              </svg>
              <span class="card-title">当前模块步骤详情</span>
            </div>
            <div class="card-body">
              <div class="step-live-line">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <circle cx="12" cy="12" r="10"></circle>
                  <polygon points="10 8 16 12 10 16 10 8" fill="currentColor"></polygon>
                </svg>
                <span id="live-state-text">准备运行……</span>
              </div>
              <div class="step-box" id="step-list-box"></div>
            </div>
          </div>

          <div class="card" style="flex: 0.56;">
            <div class="card-header">
              <svg class="card-header-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
                <polyline points="14 2 14 8 20 8"></polyline>
                <line x1="8" y1="13" x2="16" y2="13"></line>
                <line x1="8" y1="17" x2="14" y2="17"></line>
              </svg>
              <span class="card-title">完整运行记录</span>
            </div>
            <div class="card-body">
              <div id="console-limit-note" style="display:none; color:#64748b; font-size:12px; padding:0 10px 3px;">界面仅保留最近 1000 条记录</div>
              <div class="console-box" id="console-box"></div>
            </div>
          </div>
        </div>
      </div>
    </section>
  </main>

  <!-- ==================== 底部通栏操作区 ==================== -->
  <footer class="footer-bar" id="footer-bar"></footer>
</div>

<div class="toast" id="toast"></div>

<div class="modal-backdrop" id="modal-backdrop">
  <div class="modal-box">
    <div class="modal-head" id="modal-title">提示</div>
    <div class="modal-body" id="modal-body"></div>
    <div class="modal-foot" id="modal-foot"></div>
  </div>
</div>

<script>
  const state = {
    page: 1,
    config: null,
    selectedModules: new Set(["M7"]),
    reviewData: null,
    pollTimer: null,
    isRunning: false,
    isMaximized: false,
    shutdownAfterRun: false,
    shutdownScheduled: false,
  };

  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._timer);
    el._timer = setTimeout(() => el.classList.remove("show"), 2200);
  }

  function showModal(title, message, buttons) {
    const backdrop = document.getElementById("modal-backdrop");
    document.getElementById("modal-title").textContent = title;
    document.getElementById("modal-body").textContent = message;
    const foot = document.getElementById("modal-foot");
    foot.innerHTML = "";
    buttons.forEach(btn => {
      const el = document.createElement("button");
      el.type = "button";
      el.className = "btn " + (btn.cls || "btn-secondary");
      el.style.height = "34px";
      el.style.minWidth = "88px";
      el.style.padding = "0 16px";
      el.style.fontSize = "13.5px";
      el.textContent = btn.label;
      el.onclick = () => {
        backdrop.classList.remove("open");
        if (btn.onClick) btn.onClick();
      };
      foot.appendChild(el);
    });
    backdrop.classList.add("open");
  }

  function updateMaximizeIcon(isMax) {
    state.isMaximized = !!isMax;
    const svg = document.getElementById("icon-maximize");
    if (!svg) return;
    if (state.isMaximized) {
      svg.innerHTML = `
        <path d="M3.5 3.5V2a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1H9" />
        <rect x="1.2" y="3.5" width="7.5" height="7.5" rx="1" />
      `;
    } else {
      svg.innerHTML = `<rect x="1.5" y="1.5" width="9" height="9" rx="1"></rect>`;
    }
  }

  function switchPage(pageNum) {
    state.page = pageNum;
    document.body.className = "page-" + pageNum;
    document.querySelectorAll(".page").forEach(p => p.classList.remove("active"));
    document.getElementById("page-" + pageNum).classList.add("active");
    renderFooter();
  }

  function renderFooter() {
    const footer = document.getElementById("footer-bar");
    footer.innerHTML = "";

    if (state.page === 1) {
      footer.innerHTML = `
        <button type="button" class="btn btn-secondary" id="btn-exit">退出</button>
        <div class="footer-right-group">
          <label style="display:flex;align-items:center;gap:7px;margin-right:12px;white-space:nowrap;">
            <input type="checkbox" id="shutdown-after-run" ${state.shutdownAfterRun ? "checked" : ""} />
            运行结束后 3 分钟关机
          </label>
          <button type="button" class="btn btn-primary" id="btn-review">
            <span>核对运行计划</span>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
              <line x1="5" y1="12" x2="19" y2="12"></line>
              <polyline points="12 5 19 12 12 19"></polyline>
            </svg>
          </button>
        </div>
      `;
      document.getElementById("btn-exit").onclick = () => window.pywebview.api.close_window();
      document.getElementById("btn-review").onclick = submitReview;
      document.getElementById("shutdown-after-run").onchange = e => {
        state.shutdownAfterRun = e.target.checked;
      };
    } else if (state.page === 2) {
      const r = state.reviewData || {};
      let rightButtons = "";
      if (r.is_m0_only) {
        rightButtons = `
          <button type="button" class="btn btn-outline-blue" id="btn-m0-audit">M0 审计</button>
          <button type="button" class="btn btn-primary" id="btn-m0-freeze">
            <span>正式冻结 M0</span>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
              <line x1="5" y1="12" x2="19" y2="12"></line>
              <polyline points="12 5 19 12 12 19"></polyline>
            </svg>
          </button>
        `;
      } else {
        const canRun = !!(r.frozen || r.has_inherit);
        rightButtons = `
          <button type="button" class="btn btn-outline-blue" id="btn-dry-run">只读预览</button>
          <button type="button" class="btn btn-primary" id="btn-start-exec" ${canRun ? "" : "disabled"}>
            <span>开始执行</span>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
              <line x1="5" y1="12" x2="19" y2="12"></line>
              <polyline points="12 5 19 12 12 19"></polyline>
            </svg>
          </button>
        `;
      }
      footer.innerHTML = `
        <button type="button" class="btn btn-secondary" id="btn-back-setup">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <line x1="19" y1="12" x2="5" y2="12"></line>
            <polyline points="12 19 5 12 12 5"></polyline>
          </svg>
          <span>修改设置</span>
        </button>
        <div class="footer-right-group">${rightButtons}</div>
      `;
      document.getElementById("btn-back-setup").onclick = () => switchPage(1);
      if (r.is_m0_only) {
        document.getElementById("btn-m0-audit").onclick = () => launchRun(false, false);
        document.getElementById("btn-m0-freeze").onclick = () => launchRun(true, false);
      } else {
        document.getElementById("btn-dry-run").onclick = () => launchRun(false, true);
        const startBtn = document.getElementById("btn-start-exec");
        if (startBtn) startBtn.onclick = () => launchRun(false, false);
      }
    } else if (state.page === 3) {
      footer.innerHTML = `
        <button type="button" class="btn btn-secondary" id="btn-restart" ${state.isRunning ? "disabled" : ""}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <line x1="19" y1="12" x2="5" y2="12"></line>
            <polyline points="12 19 5 12 12 5"></polyline>
          </svg>
          <span>返回运行向导</span>
        </button>
        <div class="footer-right-group">
          ${state.shutdownScheduled ? '<button type="button" class="btn btn-secondary" id="btn-cancel-shutdown">取消关机</button>' : ""}
          <button type="button" class="btn btn-danger" id="btn-stop" ${state.isRunning ? "" : "disabled"}>
            <span>请求停止</span>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
              <line x1="5" y1="12" x2="19" y2="12"></line>
              <polyline points="12 5 19 12 12 19"></polyline>
            </svg>
          </button>
        </div>
      `;
      document.getElementById("btn-restart").onclick = () => {
        stopPolling();
        switchPage(1);
      };
      document.getElementById("btn-stop").onclick = confirmStop;
      const cancelShutdown = document.getElementById("btn-cancel-shutdown");
      if (cancelShutdown) cancelShutdown.onclick = async () => {
        const result = await window.pywebview.api.cancel_shutdown();
        if (result.ok) {
          state.shutdownScheduled = false;
          renderFooter();
          showToast("已取消关机");
        } else showModal("无法取消关机", result.error, [{ label: "确定", cls: "btn-primary" }]);
      };
    }
  }

  function populateSetup(cfg) {
    state.config = cfg;
    document.getElementById("input-alias").value = cfg.default_alias;

    const modGrid = document.getElementById("module-grid");
    modGrid.innerHTML = "";
    cfg.modules.forEach(mod => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "mod-btn" + (state.selectedModules.has(mod) ? " active" : "");
      btn.dataset.mod = mod;
      btn.innerHTML = `
        <svg class="check-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round">
          <polyline points="20 6 9 17 4 12"></polyline>
        </svg>
        <span>${mod}</span>
      `;
      btn.onclick = () => {
        if (state.selectedModules.has(mod)) {
          state.selectedModules.delete(mod);
          btn.classList.remove("active");
        } else {
          state.selectedModules.add(mod);
          btn.classList.add("active");
        }
      };
      modGrid.appendChild(btn);
    });

    refreshSourceOptions(cfg.runs);
    refreshAliasOptions(cfg.runs);

    const varSel = document.getElementById("select-variant");
    varSel.innerHTML = "";
    cfg.variants.forEach(v => {
      const opt = document.createElement("option");
      opt.value = v.key;
      opt.textContent = v.label;
      varSel.appendChild(opt);
    });

    const areaSel = document.getElementById("select-area");
    areaSel.innerHTML = "";
    cfg.areas.forEach(a => {
      const opt = document.createElement("option");
      opt.value = a.key;
      opt.textContent = a.label;
      if (a.key === cfg.default_area) opt.selected = true;
      areaSel.appendChild(opt);
    });

    const prodSel = document.getElementById("select-product");
    prodSel.innerHTML = "";
    cfg.products.forEach(p => {
      const opt = document.createElement("option");
      opt.value = p.key;
      opt.textContent = p.label;
      if (p.key === cfg.default_product) opt.selected = true;
      prodSel.appendChild(opt);
    });
  }

  function refreshSourceOptions(runsMap) {
    state.config.runs = runsMap;
    const srcSel = document.getElementById("select-source");
    const prev = srcSel.value || "";
    srcSel.innerHTML = `<option value="">不复用</option>`;
    Object.keys(runsMap || {}).forEach(runAlias => {
      const opt = document.createElement("option");
      opt.value = runAlias;
      opt.textContent = runAlias;
      if (runAlias === prev) opt.selected = true;
      srcSel.appendChild(opt);
    });
    onSourceChanged(false);
  }

  async function onSourceChanged(loadFrozen = true) {
    const src = document.getElementById("select-source").value;
    const throughSel = document.getElementById("select-through");
    const hint = document.getElementById("source-hint");
    throughSel.innerHTML = "";

    if (!src) {
      const opt = document.createElement("option");
      opt.value = "M6";
      opt.textContent = "M6";
      throughSel.appendChild(opt);
      hint.textContent = "不继承时使用当前别名的冻结记录。";
    } else {
      const avail = (state.config.runs[src] || []).filter(m => m !== "M1");
      const list = avail.length ? avail : ["M6"];
      list.forEach((m, idx) => {
        const opt = document.createElement("option");
        opt.value = m;
        opt.textContent = m;
        if (idx === list.length - 1) opt.selected = true;
        throughSel.appendChild(opt);
      });
      hint.textContent = "来源须通过协议、代码和产物兼容性校验。";
      if (loadFrozen) {
        await applyFrozenSelection(src, true);
      }
    }
  }

  function refreshAliasOptions(runs) {
    const picker = document.getElementById("select-existing-alias");
    picker.replaceChildren(new Option("选择已有运行别名", ""));
    Object.keys(runs || {}).forEach(alias => picker.add(new Option(alias, alias)));
    picker.disabled = picker.options.length === 1;
  }

  let frozenSelection = Promise.resolve();
  let frozenRequest = 0;
  function loadAliasSelection(alias) {
    frozenSelection = applyFrozenSelection(alias, true).catch(error => {
      showToast("无法读取冻结记录：" + error);
    });
    return frozenSelection;
  }

  async function applyFrozenSelection(alias, quiet = true) {
    const request = ++frozenRequest;
    if (!alias || !alias.trim()) return;
    const res = await window.pywebview.api.load_frozen_selection(alias.trim());
    if (request !== frozenRequest) return;
    if (res && res.error && !quiet) {
      showModal("冻结记录", res.error, [{ label: "确定", cls: "btn-primary" }]);
      return;
    }
    if (res && res.record) {
      const rec = res.record;
      if (rec.variant) document.getElementById("select-variant").value = rec.variant;
      if (rec.study_area) document.getElementById("select-area").value = rec.study_area;
      if (rec.product_combo) document.getElementById("select-product").value = rec.product_combo;
    }
  }

  async function submitReview() {
    await frozenSelection;
    const payload = {
      scope: "custom",
      alias: document.getElementById("input-alias").value,
      source: document.getElementById("select-source").value,
      through: document.getElementById("select-through").value,
      variant: document.getElementById("select-variant").value,
      area: document.getElementById("select-area").value,
      product: document.getElementById("select-product").value,
      profile: document.getElementById("select-profile").value,
      workers: document.getElementById("input-workers").value,
      memory_gib: document.getElementById("input-memory").value,
      io_workers: document.getElementById("input-io").value,
      modules: Array.from(state.selectedModules),
    };

    const res = await window.pywebview.api.prepare_review(payload);
    if (!res.ok) {
      showModal("请检查运行设置", res.error || "配置校验未通过。", [{ label: "返回修改", cls: "btn-primary" }]);
      return;
    }

    state.reviewData = res;
    renderReviewPage(res);
    switchPage(2);
  }

  function renderReviewPage(r) {
    const list = document.getElementById("review-checklist");
    list.innerHTML = "";
    r.checklist.forEach(item => {
      const row = document.createElement("div");
      row.className = "check-row";
      const iconHtml = item.ok
        ? `<div class="status-dot-ok">
             <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
               <polyline points="20 6 9 17 4 12"></polyline>
             </svg>
           </div>`
        : `<div class="status-dot-pending"></div>`;
      row.innerHTML = `<span>${item.text}</span>${iconHtml}`;
      list.appendChild(row);
    });

    document.getElementById("hw-cpu").textContent = r.cpu_text;
    document.getElementById("hw-ram").textContent = r.ram_text;
    document.getElementById("path-outputs").textContent = r.outputs_path;
    document.getElementById("path-logs").textContent = r.logs_path;

    const alertBox = document.getElementById("freeze-alert");
    if (!r.is_m0_only && !r.frozen && !r.has_inherit) {
      alertBox.classList.add("visible");
    } else {
      alertBox.classList.remove("visible");
    }
  }

  async function launchRun(freeze, dryRun) {
    const res = await window.pywebview.api.start_run(freeze, dryRun, state.shutdownAfterRun);
    if (!res.ok) {
      showModal("无法启动运行", res.error || "启动失败。", [{ label: "确定", cls: "btn-primary" }]);
      return;
    }
    state.isRunning = true;
    document.getElementById("run-alias-badge").textContent = res.run_alias;
    document.getElementById("console-box").innerHTML = "";
    document.getElementById("console-limit-note").style.display = "none";
    document.getElementById("step-list-box").innerHTML = "";
    document.getElementById("mod-status-list").innerHTML = "";
    document.getElementById("live-state-text").textContent = "准备运行……";
    document.getElementById("progress-pct").textContent = "0%";
    document.getElementById("progress-sub").textContent = "完成";
    const fill = document.getElementById("progress-fill");
    fill.classList.remove("indeterminate");
    fill.style.width = "0%";

    switchPage(3);
    startPolling();
  }

  function startPolling() {
    stopPolling();
    const poll = async () => {
      if (!state.isRunning || state.page !== 3) return;
      try {
        await pollOnce();
      } catch (error) {
        showToast("运行状态读取失败，稍后重试");
      }
      if (state.isRunning && state.page === 3) state.pollTimer = setTimeout(poll, 250);
    };
    poll();
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
  }

  async function pollOnce() {
    if (state.page !== 3) return;
    const snap = await window.pywebview.api.poll_status();
    if (!snap) return;

    const liveState = document.getElementById("live-state-text");
    liveState.textContent = snap.state_text;
    liveState.title = snap.state_text;
    document.getElementById("timing-text").textContent = snap.timing_text;
    document.getElementById("progress-pct").textContent = snap.pct_text;
    document.getElementById("progress-sub").textContent = snap.sub_text;

    const fill = document.getElementById("progress-fill");
    if (snap.fraction === null || snap.fraction === undefined) {
      fill.classList.add("indeterminate");
    } else {
      fill.classList.remove("indeterminate");
      fill.style.width = Math.max(0, Math.min(100, snap.fraction * 100)).toFixed(1) + "%";
    }

    const modList = document.getElementById("mod-status-list");
    modList.innerHTML = "";
    (snap.modules || []).forEach(m => {
      const row = document.createElement("div");
      row.className = "mod-status-row";
      let cls = "st-waiting";
      let badgeHtml = `
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#64748b" stroke-width="1.8">
          <circle cx="12" cy="12" r="9"></circle>
          <polyline points="12 7 12 12 15 14"></polyline>
        </svg>`;
      if (m.state === "passed" || m.state === "reused") {
        cls = "st-passed";
        badgeHtml = `
          <div class="status-dot-ok" style="width:17px;height:17px;">
            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
              <polyline points="20 6 9 17 4 12"></polyline>
            </svg>
          </div>`;
      } else if (m.state === "running") {
        cls = "st-running";
        badgeHtml = `
          <svg class="spinner-svg" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="#1867d2" stroke-width="2.4" stroke-linecap="round" stroke-dasharray="6 4">
            <circle cx="12" cy="12" r="8"></circle>
          </svg>`;
      } else if (m.state === "failed") {
        cls = "st-failed";
        badgeHtml = `
          <div class="status-dot-ok" style="width:17px;height:17px;background:#dc2626;">
            <span style="font-size:11px;font-weight:700;line-height:1;">!</span>
          </div>`;
      } else if (m.state === "interrupted") {
        cls = "st-interrupted";
      }

      row.innerHTML = `
        <div class="mod-status-left">
          <span class="mod-code ${m.state === 'running' ? 'running' : ''}">${m.name}</span>
          <span class="${cls}">${m.label}</span>
        </div>
        <div class="mod-status-right">
          <span class="${cls}">${m.label}</span>
          ${badgeHtml}
        </div>
      `;
      modList.appendChild(row);
    });

    const stepBox = document.getElementById("step-list-box");
    stepBox.innerHTML = "";
    (snap.steps || []).forEach(s => {
      const div = document.createElement("div");
      div.textContent = `${s.name}   ${s.label}`;
      stepBox.appendChild(div);
    });

    if (snap.new_logs && snap.new_logs.length > 0) {
      const consoleBox = document.getElementById("console-box");
      const atBottom = consoleBox.scrollHeight - consoleBox.scrollTop - consoleBox.clientHeight < 28;
      const fragment = document.createDocumentFragment();
      snap.new_logs.forEach(entry => {
        const line = document.createElement("div");
        line.className = "log-line";
        const lvl = document.createElement("span");
        lvl.className = "lvl-" + entry.level;
        lvl.textContent = `[${entry.level.padEnd(5, " ")}] `;
        const msg = document.createTextNode(entry.module ? `${entry.module}  ${entry.text}` : entry.text);
        line.appendChild(lvl);
        line.appendChild(msg);
        fragment.appendChild(line);
      });
      consoleBox.appendChild(fragment);
      // 限制页面节点数量，日志文件仍由各模块独立保存。
      const maxVisible = 1000;
      const excess = consoleBox.children.length - maxVisible;
      if (excess > 0) {
        document.getElementById("console-limit-note").style.display = "block";
        const previousHeight = consoleBox.scrollHeight;
        for (let i = 0; i < excess; i++) consoleBox.firstElementChild.remove();
        if (!atBottom) consoleBox.scrollTop -= previousHeight - consoleBox.scrollHeight;
      }
      if (atBottom) {
        consoleBox.scrollTop = consoleBox.scrollHeight;
      }
    }

    if (snap.finished) {
      state.isRunning = false;
      state.shutdownScheduled = !!snap.shutdown_scheduled;
      if (snap.shutdown_message) showToast(snap.shutdown_message);
      stopPolling();
      renderFooter();
    }
  }

  function confirmStop() {
    showModal(
      "停止运行",
      "请求在下一个进度检查点停止运行？当前计算可能需要一段时间才能结束。",
      [
        { label: "继续运行", cls: "btn-secondary" },
        {
          label: "请求停止",
          cls: "btn-danger",
          onClick: async () => {
            await window.pywebview.api.request_stop();
            showToast("已发送停止信号，等待当前检查点结束");
          }
        }
      ]
    );
  }

  let launcherReady = false;
  const startupTimer = setTimeout(() => {
    if (!launcherReady) showModal("启动未完成", "桌面服务未就绪，请关闭窗口后重试。",
                                  [{ label: "确定", cls: "btn-primary" }]);
  }, 12000);
  window.addEventListener("pywebviewready", async () => {
    for (const direction of ["n", "s", "w", "e", "nw", "ne", "sw", "se"]) {
      const edge = document.createElement("div");
      edge.className = "resize-edge resize-" + direction;
      let drag = null;
      let latest = null;
      let sending = false;
      const send = async () => {
        if (sending || !latest) return;
        sending = true;
        while (latest) {
          const bounds = latest;
          latest = null;
          await window.pywebview.api.resize_window(bounds);
        }
        sending = false;
      };
      edge.addEventListener("pointerdown", async event => {
        if (event.button !== 0) return;
        event.preventDefault();
        edge.setPointerCapture(event.pointerId);
        const initial = {x: event.screenX, y: event.screenY, pointer: event.pointerId};
        drag = initial;
        const bounds = await window.pywebview.api.window_bounds();
        if (drag === initial) initial.bounds = bounds;
      });
      edge.addEventListener("pointermove", event => {
        if (!drag || !drag.bounds || drag.pointer !== event.pointerId) return;
        const b = drag.bounds;
        const dx = event.screenX - drag.x, dy = event.screenY - drag.y;
        const width = Math.max(600, b.width + (direction.includes("e") ? dx : direction.includes("w") ? -dx : 0));
        const height = Math.max(480, b.height + (direction.includes("s") ? dy : direction.includes("n") ? -dy : 0));
        latest = {x: direction.includes("w") ? b.x + b.width - width : b.x,
                  y: direction.includes("n") ? b.y + b.height - height : b.y, width, height};
        send().catch(() => { sending = false; });
      });
      edge.addEventListener("pointerup", () => { drag = null; });
      edge.addEventListener("pointercancel", () => { drag = null; });
      document.body.appendChild(edge);
    }
    renderFooter();

    // 绑定顶部蓝色卡片右上角窗口控制三键及双击最大化
    document.getElementById("win-minimize").onclick = () => window.pywebview.api.minimize_window();
    document.getElementById("win-maximize").onclick = async () => {
      const res = await window.pywebview.api.toggle_maximize();
      if (res) updateMaximizeIcon(res.maximized);
    };
    document.getElementById("banner-drag-area").ondblclick = async () => {
      const res = await window.pywebview.api.toggle_maximize();
      if (res) updateMaximizeIcon(res.maximized);
    };
    document.getElementById("win-close").onclick = () => {
      if (state.isRunning) {
        confirmStop();
      } else {
        window.pywebview.api.close_window();
      }
    };

    let cfg;
    try {
      cfg = await window.pywebview.api.get_initial_config();
      if (!cfg || cfg.error) throw new Error(cfg?.error || "桌面服务未返回运行配置。");
      populateSetup(cfg);
      launcherReady = true;
    } catch (error) {
      showModal("无法读取运行配置", String(error), [{ label: "关闭", cls: "btn-primary" }]);
      return;
    } finally {
      clearTimeout(startupTimer);
    }

    document.getElementById("btn-reset-date").onclick = async () => {
      const prefix = cfg.default_alias;
      document.getElementById("input-alias").value = prefix;
      await loadAliasSelection(prefix);
      showToast("已重置运行别名前缀：" + prefix);
    };

    document.getElementById("input-alias").addEventListener("blur", e => {
      loadAliasSelection(e.target.value);
    });
    document.getElementById("select-existing-alias").addEventListener("change", e => {
      const alias = e.target.value;
      e.target.selectedIndex = 0;
      if (!alias) return;
      document.getElementById("input-alias").value = alias;
      loadAliasSelection(alias);
    });

    document.getElementById("select-source").addEventListener("change", () => onSourceChanged(true));

    ["input-workers", "input-memory", "input-io"].forEach(id => {
      document.getElementById(id).addEventListener("input", () => {
        document.getElementById("select-profile").value = "custom";
      });
    });

    document.querySelectorAll(".copy-btn").forEach(btn => {
      btn.onclick = async () => {
        const targetId = btn.dataset.copyTarget;
        const val = document.getElementById(targetId).textContent;
        try { await navigator.clipboard.writeText(val); } catch (e) {}
        await window.pywebview.api.copy_text(val);
        showToast("已复制路径：" + val);
      };
    });

    document.getElementById("btn-mx").onclick = async () => {
      const res = await window.pywebview.api.open_mx();
      if (res && res.error) {
        showModal("MX 无法打开", res.error, [{ label: "确定", cls: "btn-primary" }]);
      } else if (res && res.runs) {
        refreshSourceOptions(res.runs);
        refreshAliasOptions(res.runs);
      }
    };
  });
</script>
</body>
</html>
"""


# ==============================================================================
# PyWebView JS-Python 后端桥接控制器（复用既有调度、冻结校验与后台执行线程）
# ==============================================================================

class WebDesktopBridge:
    """将现代 HTML5/CSS3/SVG 无边框界面与既有调度、冻结校验及后台线程无缝桥接。"""

    execute = execute

    def __init__(self):
        self.window = None
        self.params = None
        self.dag = None
        self.matrix = None
        self.runs = {}
        self.pending_args = None
        self.cancel = threading.Event()
        self.messages = queue.Queue()
        self.log_events = queue.SimpleQueue()
        self.worker = None
        self.meter = None
        self.log_line = 0
        self.terminal_state = None
        self.is_maximized = False
        self.shutdown_scheduled = False
        self.shutdown_message = ""

    def get_initial_config(self):
        from .desktop_setup import available_runs
        from .run_module import ROOT, DEFAULT_CONFIG, load_config
        try:
            self.params = load_config(DEFAULT_CONFIG)
            self.dag = load_config(ROOT / "workflow/dag.yaml")
            self.matrix = load_config(ROOT / "config/specification_matrix.yaml")
            self.runs = available_runs(ROOT, self.params)
        except Exception as error:
            return {"error": str(error)}

        variants = []
        for key in self.matrix.get("selectable_variants", []):
            lbl = self.matrix.get("variant_labels", {}).get(key, {}).get("label", key)
            text = f"{lbl} · {key}" if lbl and lbl != key else key
            variants.append({"key": key, "label": text})

        areas = []
        area_opts = self.params.get("study_area", {}).get("options", {"rectangle": {}})
        for key, info in area_opts.items():
            lbl = info.get("label", key)
            areas.append({"key": key, "label": f"{lbl} · {key}"})

        main_prod = self.params["products"]["main"]
        products = []
        for key in self.params["products"]["combinations"]:
            label = "主产品" if key == main_prod else key.replace("__", " / ")
            products.append({"key": key, "label": label})

        return {
            "default_alias": f"{date.today().isoformat()}_",
            "modules": list(self.dag["modules"].keys()),
            "runs": self.runs,
            "variants": variants,
            "areas": areas,
            "default_area": self.params.get("study_area", {}).get("default", "rectangle"),
            "products": products,
            "default_product": main_prod,
        }

    def load_frozen_selection(self, alias):
        from .desktop_setup import frozen_record
        from .run_module import ROOT
        try:
            record = frozen_record(ROOT, self.params, (alias or "").strip())
            return {"record": record}
        except ValueError as error:
            return {"error": str(error)}

    def prepare_review(self, values):
        from .desktop_setup import build_request
        from .run_module import ROOT
        try:
            args, plan, resources, frozen, runtime = build_request(values)
        except (ValueError, KeyError, OSError) as error:
            return {"ok": False, "error": str(error)}

        self.pending_args = args
        is_m0_only = plan["modules"] == ["M0"]
        checklist = [
            {"text": f"运行别名（{args.run_alias}）", "ok": True},
            {"text": f"模块顺序（{' → '.join(plan['modules'])}）", "ok": True},
            {
                "text": f"上游来源（{args.inherit_from} · 至 {args.inherit_through}）"
                if args.inherit_from else "上游来源（当前别名）",
                "ok": True,
            },
            {"text": f"研究区（{args.study_area}）", "ok": True},
            {"text": f"方案（{args.variant}）", "ok": True},
            {"text": f"数据（{args.product_combo}）", "ok": True},
            {
                "text": f"运行身份（{'已有冻结' if frozen else '尚未冻结 M0'}）",
                "ok": bool(frozen),
            },
        ]

        info = resources["hardware"]
        ram = info.get("total_memory_gib")
        return {
            "ok": True,
            "is_m0_only": is_m0_only,
            "frozen": bool(frozen),
            "has_inherit": bool(args.inherit_from),
            "checklist": checklist,
            "cpu_text": f"{info.get('logical_cpu', '--')} 个逻辑处理器",
            "ram_text": f"物理内存 {ram:.2f} GiB" if ram is not None else "物理内存未知",
            "outputs_path": str(ROOT / self.params["output"]["outputs"] / args.run_alias),
            "logs_path": str(ROOT / self.params["output"]["logs"] / args.run_alias),
            "runtime_notes": list(runtime[1:3]) if runtime else [],
        }

    def start_run(self, freeze=False, dry_run=False, shutdown_after=False):
        if self.pending_args is None:
            return {"ok": False, "error": "缺少运行计划，请返回设置页重新核对。"}
        if self.worker and self.worker.is_alive():
            return {"ok": False, "error": "当前已有任务正在运行。"}
        if self.shutdown_scheduled:
            return {"ok": False, "error": "请先取消已安排的关机。"}
        if shutdown_after and os.name != "nt":
            return {"ok": False, "error": "运行结束后关机仅支持 Windows。"}

        args = self.pending_args
        args.freeze = bool(freeze)
        args.dry_run = bool(dry_run)

        self.cancel.clear()
        while not self.messages.empty():
            try:
                self.messages.get_nowait()
            except queue.Empty:
                break
        while not self.log_events.empty():
            try:
                self.log_events.get_nowait()
            except queue.Empty:
                break

        self.log_line = 0
        self.terminal_state = None
        self.meter = RunProgress()
        self.shutdown_message = ""
        def run_and_schedule():
            self.execute(args)
            if shutdown_after and not dry_run and not self.cancel.is_set():
                try:
                    subprocess.run(["shutdown", "/s", "/t", "180"], check=True,
                                   capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    self.shutdown_scheduled = True
                    self.shutdown_message = "已安排 3 分钟后关机，可点击取消关机。"
                except (OSError, subprocess.CalledProcessError) as error:
                    self.shutdown_message = f"安排关机失败：{error}"
        self.worker = threading.Thread(target=run_and_schedule, daemon=False)
        self.worker.start()
        return {"ok": True, "run_alias": args.run_alias}

    def poll_status(self):
        if self.meter is None:
            return None
        snapshot = self.meter.snapshot()
        self.meter.observe(snapshot)
        event = snapshot["event"]
        terminal = snapshot["terminal"]
        if terminal:
            self.terminal_state = terminal

        pending = "已请求停止，等待当前计算到达检查点" if self.cancel.is_set() and not terminal else ""
        summary = " · ".join(
            filter(None, (event.module, event.stage, event.detail,
                          f"{event.operation or '文件'} {event.path}" if event.path else "",
                          pending, LABELS.get(terminal, "")))
        )
        state_text = f"正在运行：{summary}" if summary and not terminal else (summary or "准备运行……")

        fraction = snapshot["overall"] if snapshot["overall"] is not None else snapshot["fraction"]
        if terminal and fraction is None:
            fraction = 0.0

        if fraction is not None:
            pct_text = f"{100 * fraction:.0f}%"
            sub_text = "完成" if snapshot["overall"] is not None else "当前步骤"
        else:
            pct_text = "0%"
            sub_text = LABELS.get(terminal, "等待")

        count = f"  ·  {event.done}/{event.total or '未知'} {event.unit}" if event.unit else ""
        timing_text = (
            f"已用 {duration(snapshot['elapsed'])}  ·  "
            f"当前步骤剩余 {duration(snapshot['eta'])}  ·  "
            f"模块剩余 {duration(snapshot['module_eta'])}{count}"
        )

        modules = [
            {"name": mod, "state": st, "label": LABELS.get(st, st)}
            for mod, st in snapshot["modules"].items()
        ]
        steps = [
            {"name": key, "state": st, "label": LABELS.get(st, st)}
            for key, st in snapshot["steps"].items()
        ]

        new_logs = []
        while len(new_logs) < 300:
            try:
                ev = self.log_events.get_nowait()
            except queue.Empty:
                break
            level = {"failed": "ERROR", "exited": "WARN", "conditional_skipped": "WARN"}.get(ev.state, "INFO")
            msg = " · ".join(filter(None, (ev.stage, ev.detail)))
            new_logs.append({"level": level, "module": ev.module or "", "text": msg})
            if ev.path:
                new_logs.append({
                    "level": level,
                    "module": ev.module or "",
                    "text": f"{ev.operation or '路径'}  {ev.path}",
                })

        finished = False
        result = None
        if self.log_events.empty() and (not self.worker or not self.worker.is_alive()):
            try:
                _, result = self.messages.get_nowait()
            except queue.Empty:
                pass
        if result is not None and (not self.worker or not self.worker.is_alive()):
            finished = True
            level = "ERROR" if (self.terminal_state == "failed") else "INFO"
            for line in (result or "").splitlines():
                new_logs.append({"level": level, "module": "", "text": line})

        if not finished and self.worker and not self.worker.is_alive() and self.messages.empty() and self.log_events.empty():
            finished = True

        return {
            "state_text": state_text,
            "pct_text": pct_text,
            "sub_text": sub_text,
            "fraction": fraction,
            "timing_text": timing_text,
            "modules": modules,
            "steps": steps,
            "new_logs": new_logs,
            "finished": finished,
            "shutdown_scheduled": self.shutdown_scheduled,
            "shutdown_message": self.shutdown_message,
        }

    def request_stop(self):
        self.cancel.set()
        return {"ok": True}

    def cancel_shutdown(self):
        if not self.shutdown_scheduled:
            return {"ok": False, "error": "没有由本次运行安排的关机。"}
        try:
            subprocess.run(["shutdown", "/a"], check=True, capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.CalledProcessError) as error:
            return {"ok": False, "error": str(error)}
        self.shutdown_scheduled = False
        return {"ok": True}

    def copy_text(self, text):
        val = str(text or "")
        if os.name == "nt":
            try:
                subprocess.run(
                    ["clip"],
                    input=val.encode("utf-16le"),
                    check=False,
                    creationflags=0x08000000,
                )
            except Exception:
                pass
        return {"ok": True}

    def open_mx(self):
        from .desktop_setup import available_runs
        from .run_module import ROOT
        try:
            # Tk 使用独立进程的主线程，避免阻塞 WebView 窗口线程。
            result = subprocess.run([sys.executable, "-m", "src.MX.scr_remove_run"], cwd=ROOT,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode not in (0, 130):
                return {"error": "MX 清理窗口未能正常结束。"}
            self.runs = available_runs(ROOT, self.params)
            return {"ok": True, "runs": self.runs}
        except Exception as error:
            return {"error": str(error)}

    def minimize_window(self):
        if self.window:
            try:
                self.window.minimize()
            except Exception:
                pass
        return {"ok": True}

    def window_bounds(self):
        """返回当前窗口坐标和尺寸。"""
        if not self.window or self.is_maximized:
            return None
        return {key: int(getattr(self.window, key)) for key in ("x", "y", "width", "height")}

    def resize_window(self, bounds):
        """应用拖拽得到的位置和尺寸。"""
        if not self.window or self.is_maximized:
            return
        x, y, width, height = (int(bounds[key]) for key in ("x", "y", "width", "height"))
        if width < 600 or height < 480:
            return
        if x != self.window.x or y != self.window.y:
            self.window.move(x, y)
        self.window.resize(width, height)

    def toggle_maximize(self):
        if self.window:
            try:
                if self.is_maximized:
                    self.window.restore()
                    self.is_maximized = False
                else:
                    self.window.maximize()
                    self.is_maximized = True
            except Exception:
                pass
        return {"maximized": self.is_maximized}

    def close_window(self):
        if self.worker and self.worker.is_alive():
            self.cancel.set()
            return
        if self.window:
            self.window.destroy()


# ==============================================================================
# 兼容保留向导基类与无 pywebview 时的 Tkinter 回退实现
# ==============================================================================

class DesktopWizard(WizardPanel):
    """将既有向导的问题与回退协议映射到桌面控件。"""
    def __init__(self, root, frame):
        super().__init__("骤旱科学分析启动器")
        self.root, self.frame = root, frame
        self.navigation = True
        self.closed = False
        self.response = None

    def rewind(self):
        super().rewind()

    def close(self):
        self.closed = True
        if self.response is not None:
            self.response.set("__close__")

    def question(self, prompt, options=None, default=None, *, section="运行设置", details=(), hint="", check=None, multi=False):
        for widget in self.frame.winfo_children():
            widget.destroy()
        ttk.Label(self.frame, text=section, style="Section.TLabel").pack(anchor="w", pady=(0, 8))
        ttk.Label(self.frame, text=prompt, style="Question.TLabel", wraplength=860).pack(anchor="w", pady=(0, 12))
        if details:
            box = ScrolledText(self.frame, height=min(12, max(3, len(details))), wrap="word", font=("Microsoft YaHei UI", 10))
            box.pack(fill="both", expand=True, pady=(0, 12))
            box.insert("1.0", "\n".join(str(x) for x in details))
            box.configure(state="disabled")
        if hint:
            ttk.Label(self.frame, text=hint, wraplength=860).pack(anchor="w", pady=(0, 8))
        self.response = tk.StringVar(value="")
        field = tk.StringVar(value="" if default is None else str(default))
        if options is not None:
            listing = ttk.Frame(self.frame)
            listing.pack(fill="both", expand=True)
            tree = ttk.Treeview(listing, columns=("label", "description"), show="headings", height=min(10, len(options)), selectmode="extended" if multi else "browse")
            tree.heading("label", text="选项")
            tree.heading("description", text="说明")
            tree.column("label", width=300, stretch=True)
            tree.column("description", width=450, stretch=True)
            scrollbar = ttk.Scrollbar(listing, orient="vertical", command=tree.yview)
            tree.configure(yscrollcommand=scrollbar.set)
            tree.pack(side="left", fill="both", expand=True)
            scrollbar.pack(side="right", fill="y")
            for i, (key, label, description) in enumerate(options):
                tree.insert("", "end", iid=str(i), values=(label, description))
            selected = next((str(i) for i, row in enumerate(options) if row[0] == default), "0")
            tree.selection_set(selected)
            tree.focus(selected)
            tree.see(selected)
            tree.bind("<Double-1>", lambda event: self.response.set("submit"))
            tree.bind("<Return>", lambda event: self.response.set("submit"))
            tree.focus_set()
        else:
            entry = ttk.Entry(self.frame, textvariable=field)
            entry.pack(fill="x", pady=4)
            entry.bind("<Return>", lambda event: self.response.set("submit"))
            entry.focus_set()
        error = ttk.Label(self.frame, foreground="#a42020", wraplength=860)
        error.pack(anchor="w", pady=8)
        buttons = ttk.Frame(self.frame)
        buttons.pack(fill="x", side="bottom", pady=(12, 0))
        ttk.Button(buttons, text="上一步", command=lambda: self.response.set("back")).pack(side="left")
        ttk.Button(buttons, text="退出", command=lambda: self.response.set("__close__")).pack(side="left", padx=8)
        ttk.Button(buttons, text="确定并继续  →", style="Primary.TButton", command=lambda: self.response.set("submit")).pack(side="right")
        while True:
            self.root.wait_variable(self.response)
            action = self.response.get()
            if action == "__close__" or self.closed:
                raise KeyboardInterrupt
            if action == "back":
                raise WizardBack
            try:
                if options is not None:
                    selection = tree.selection()
                    if not selection:
                        raise ValueError("请选择一个选项。")
                    value = [options[int(index)][0] for index in selection] if multi else options[int(selection[0])][0]
                else:
                    value = field.get().strip() or default
                return check(value) if check else value
            except ValueError as failure:
                error.configure(text=str(failure))

    def menu(self, prompt, options, default=None, *, section="运行设置", check=None, details=()):
        replayed, value = self.replay(prompt) if self.navigation else (False, None)
        if replayed:
            return value
        saved = self.answers.get(prompt)
        if saved in {row[0] for row in options}:
            default = saved
        value = self.question(prompt, options, default, section=section, details=details, check=check)
        self.answers[prompt] = value
        return self.record(prompt, value)

    def select_modules(self, modules):
        prompt = "选择目标模块"
        if self.navigation:
            replayed, value = self.replay(prompt)
            if replayed:
                return value
        options = tuple((key, f"{key}  {info['name']}", "自动包含必需上游") for key, info in modules.items())
        selected = self.question(prompt, options, "M7", section="01/05  运行范围",
                                 hint="按住 Ctrl 可多选；依赖模块会自动加入。", multi=True)
        ordered = [key for key in modules if key in selected]
        return self.record(prompt, ordered)

    def ask(self, prompt, check, default=None, *, details=(), section="运行设置", hint="", rows=(), track=True):
        if track and self.navigation:
            replayed, value = self.replay(prompt)
            if replayed:
                return value
        default = self.answers.get(prompt, default)
        value = self.question(prompt, default=default, section=section, details=details, hint=hint, check=check)
        self.answers[prompt] = value
        return self.record(prompt, value) if track else value


def _enable_windows_dpi_awareness():
    """在 Windows 上启用每显示器高 DPI 感知，消除位图模糊拉伸。"""
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def _launch_pywebview():
    """启动无标题栏、支持系统边缘缩放的 Edge WebView2 界面。"""
    bridge = WebDesktopBridge()
    window = webview.create_window(
        title="骤旱科学分析启动器",
        html=DESKTOP_HTML,
        width=1080,
        height=766,
        min_size=(600, 480),
        frameless=True,
        resizable=True,
        easy_drag=False,
        background_color="#e8f0fa",
    )
    bridge.window = window
    # 避免 pywebview 递归反射 bridge.window 内的 WinForms / WebView2 COM 对象。
    window.expose(
        bridge.get_initial_config, bridge.load_frozen_selection, bridge.prepare_review,
        bridge.start_run, bridge.poll_status, bridge.request_stop, bridge.copy_text,
        bridge.open_mx, bridge.minimize_window, bridge.toggle_maximize, bridge.close_window,
        bridge.window_bounds, bridge.resize_window, bridge.cancel_shutdown,
    )

    def on_closing():
        if bridge.worker and bridge.worker.is_alive():
            bridge.cancel.set()

    window.events.closing += on_closing
    webview.start(gui="edgechromium" if os.name == "nt" else None, http_server=False)


class DesktopApp:
    """兼容外部以 `DesktopApp(root)` 方式拉起的入口封装。"""
    def __init__(self, root):
        self.root = root
        if webview is not None:
            root.withdraw()
            root.after(10, self._run_web_and_quit)
        else:
            root.title("骤旱科学分析启动器")
            root.geometry("1060x780")
            root.configure(background="#e8f0fa")
            style = ttk.Style(root)
            style.theme_use("clam")
            apply_gemini_style(root, style)
            frame = ttk.Frame(root, padding=24)
            frame.pack(fill="both", expand=True)
            self.wizard = DesktopWizard(root, frame)
            root.after(40, self.start_wizard)

    def _run_web_and_quit(self):
        try:
            _launch_pywebview()
        finally:
            if self.root and self.root.winfo_exists():
                self.root.destroy()

    def start_wizard(self):
        from .run_module import DEFAULT_CONFIG, wizard
        try:
            wizard(argparse.Namespace(config_path=DEFAULT_CONFIG, run_id=None, variant="main"), self.wizard)
        except (KeyboardInterrupt, EOFError):
            pass
        finally:
            if self.root and self.root.winfo_exists():
                self.root.destroy()


def main():
    """启动主窗口：优先使用 PyWebView (Edge WebView2) 实现 1:1 浏览器级高精界面。"""
    _enable_windows_dpi_awareness()

    if webview is not None:
        try:
            _launch_pywebview()
            return 0
        except Exception as error:
            print(f"桌面启动失败：{error}", file=sys.stderr)
            return 1

    print("[提示] 未检测到 pywebview，已自动回退至基础界面；运行 `pip install pywebview` 可启用 1:1 高精现代界面。", file=sys.stderr)
    root = tk.Tk()
    DesktopApp(root)
    root.mainloop()
    return 0
