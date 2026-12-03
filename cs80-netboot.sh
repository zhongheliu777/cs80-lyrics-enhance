#!/bin/sh
# CS80 开机网络决策（AUDIT8_NETBOOT）
#
# 规则（用户 2026-12-03 确认）：
#   1. 有线 eth0 有外网 → WiFi 和热点**都不要开**（有网开热点没意义）
#   2. 有线没网 → 试连已保存的 WiFi（cs80-sta）
#   3. WiFi 也连不上 → 自动开热点，手机随时能连上控制盒子
#
# 注意 UWE5621DS 这颗芯片 AP/STA 互斥：先判有线再动 wlan0，
# 避免在热点已经起来的时候去 nmcli 扫描/切 STA 把芯片锁死。
LOG=/root/.cs80_panel/netboot.log
log() { echo "$(date '+%H:%M:%S') $*" >> "$LOG"; }
PING_TARGET=${CS80_NET_PING:-223.5.5.5}

# 有默认路由且能 ping 通公网 = 有外网
net_ok() {
  ip route 2>/dev/null | grep -q '^default ' || return 1
  ping -c 2 -W 2 "$PING_TARGET" >/dev/null 2>&1
}

# 有外网且默认路由走的是有线（不是 wlan0）
eth_net_ok() {
  dev=$(ip route 2>/dev/null | awk '/^default / {print $5; exit}')
  [ -n "$dev" ] && [ "$dev" != "wlan0" ] || return 1
  net_ok
}

ap_running() {
  iw dev wlan0 info 2>/dev/null | grep -q 'type AP'
}

# 有网时把 WiFi 和热点都关掉；配置保留，不删 cs80-sta
turn_wifi_off() {
  systemctl stop cs80-ap.service >/dev/null 2>&1
  [ -e /sys/class/net/wlan0 ] || return 0
  nmcli dev set wlan0 managed yes >/dev/null 2>&1
  nmcli con down cs80-sta >/dev/null 2>&1
  nmcli con modify cs80-sta connection.autoconnect no >/dev/null 2>&1
}

start_ap() {
  if ap_running; then
    log "热点已在广播，跳过启动"
    return 0
  fi
  log "启动热点服务"
  systemctl start cs80-ap.service >/dev/null 2>&1
  sleep 4
  if ap_running; then
    log "热点已广播（10.42.0.1）"
  else
    log "热点启动失败，检查 cs80-ap.service / cs80-ap.sh"
  fi
}

log "=== netboot start ==="

# 1) 有线有外网：WiFi 和热点全关，直接结束（不用等 wlan0）
if eth_net_ok; then
  log "eth0 有外网 → 关闭 WiFi 和热点"
  turn_wifi_off
  log "完成：保持有线联网，wlan0 空闲"
  exit 0
fi
log "eth0 没有外网"

# 2) 等 wlan0 出现（WiFi 驱动可能比本服务晚）
i=0
while [ ! -e /sys/class/net/wlan0 ] && [ "$i" -lt 45 ]; do
  sleep 1
  i=$((i + 1))
done
if [ ! -e /sys/class/net/wlan0 ]; then
  log "wlan0 未出现，开热点兜底"
  start_ap
  exit 0
fi
sleep 2

# 3) 没外网 → 试已保存的 WiFi
if nmcli -t -f NAME con show 2>/dev/null | grep -qx 'cs80-sta'; then
  log "尝试连接已保存的 WiFi"
  nmcli dev set wlan0 managed yes >/dev/null 2>&1
  nmcli con up cs80-sta >/dev/null 2>&1
  i=0
  while [ "$i" -lt 30 ]; do
    if ip -4 -o addr show wlan0 2>/dev/null | grep -q 'inet '; then
      IP=$(ip -4 -o addr show wlan0 | awk '{print $4}' | cut -d/ -f1)
      log "连上 WiFi，wlan0=$IP，不开热点"
      exit 0
    fi
    sleep 1
    i=$((i + 1))
  done
  log "WiFi 连接超时（30 秒），回退热点"
  nmcli con down cs80-sta >/dev/null 2>&1
  sleep 2
else
  log "没有已保存的 WiFi"
fi

# 4) 彻底没网 → 自动开热点
start_ap
log "完成"
