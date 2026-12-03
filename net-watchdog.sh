#!/bin/sh
# CS80 电视盒子 · 网络看门狗（AUTO_AP_PATCH）
#
# 背景：盒子放一晚上后网络掉线，拔插网线没用、必须重启。
# 说明问题不在 DHCP/链路层（否则拔插能好），怀疑是内存泄漏拖垮网络子系统：
#   Chromium Shmem 泄漏 → 可用内存见底 → 内核网络缓冲区/进程拿不到资源 → 断网。
#   重启清空内存 → 恢复。所以本看门狗最终手段是 reboot。
#
# 策略（2026-12-03 调整）：
#   1. ping 网关，通则退出（99.9% 的情况，零开销）
#   2. 不通 → 先留现场日志（内存、网卡、进程）
#   3. **先开热点兜底**：手机立刻能连上盒子，不必等重启（AUTO_AP=1 默认开）
#   4. 热点起不来 → 轻量重启网络服务 → 还不行 → reboot
#   5. 外网恢复后自动关掉热点，回到「有网不开 WiFi」状态
#
# 防误判：
#   - 连续 FAIL_N 次才动作，避免偶发丢包就切热点
#   - 开机后宽限 GRACE 秒，避免 DHCP 还没拿到地址就误判
#   - 热点已经顶上且外网没恢复时，本轮直接退出，不反复折腾芯片
set -u

GW=${NET_GW:-}
IFACE=${NET_IFACE:-}
PING_N=${PING_N:-3}
FAIL_N=${FAIL_N:-2}       # 连续几次不通才动作（每2分钟一次 → 约4分钟）
GRACE=${GRACE:-180}       # 开机后宽限秒数
STATE=/tmp/net-watchdog-fails
BOOT_T=/tmp/net-watchdog-boot
ENABLE_REBOOT=${ENABLE_REBOOT:-0}   # 设 0 则只记录不重启（调试用）
AUTO_AP=${AUTO_AP:-1}               # AUTO_AP_PATCH: 断网自动开热点
AP_SERVICE=cs80-ap.service
PING_TARGET=${CS80_NET_PING:-223.5.5.5}
FAIL_LOG=/var/log/net-watchdog.log
MEM_LOG=/var/log/cs80-memmon.log   # MEMMON_PATCH: 内存趋势日志（有 logrotate 限制）
MEM_HI=${MEM_HI:-600}             # MEMMON_PATCH: 可用内存低于此值(MB)才记，平时不产生日志
MEM_LOW=${MEM_LOW:-200}           # MEM_GUARD: 可用内存低于此值(MB)才动手救
MEM_FAIL_N=${MEM_FAIL_N:-2}       # MEM_GUARD: 连续几次低于阈值才动手（每2分钟一次 → 4分钟）
MEM_STATE=/tmp/net-watchdog-memfails

log() { echo "$(date '+%m-%d %H:%M:%S') net-watchdog: $*" >> "$FAIL_LOG" 2>/dev/null; }

# ---- AUTO_AP_PATCH: 热点状态与切换 ----
ap_running() {
  iw dev wlan0 info 2>/dev/null | grep -q 'type AP'
}

eth_has_net() {
  local dev
  dev=$(ip route 2>/dev/null | awk '/^default / {print $5; exit}')
  [ -n "$dev" ] && [ "$dev" != wlan0 ] || return 1
  ping -c 2 -W 2 "$PING_TARGET" >/dev/null 2>&1
}

start_ap_now() {
  ap_running && return 0
  [ -e /sys/class/net/wlan0 ] || return 1
  log "断网兜底：断开 STA 并启动热点"
  nmcli con down cs80-sta >/dev/null 2>&1
  nmcli dev set wlan0 managed no >/dev/null 2>&1
  sleep 2
  systemctl start "$AP_SERVICE" >/dev/null 2>&1
  sleep 5
  if ap_running; then
    log "热点已广播 10.42.0.1（手机可直连控制）"
    return 0
  fi
  log "热点启动失败，继续走网络服务重启/reboot"
  return 1
}

stop_ap_now() {
  ap_running || return 0
  log "外网已恢复，关闭热点"
  systemctl stop "$AP_SERVICE" >/dev/null 2>&1
  nmcli dev set wlan0 managed yes >/dev/null 2>&1
  nmcli con down cs80-sta >/dev/null 2>&1
  nmcli con modify cs80-sta connection.autoconnect no >/dev/null 2>&1
}

# MEMMON_PATCH: 只在内存吃紧时记一行（抓泄漏趋势，平时零日志、零开销）
memmon() {
  local av=$(awk '/MemAvailable/ {printf "%.0f",$2/1024}' /proc/meminfo 2>/dev/null)
  [ -z "$av" ] && return
  [ "$av" -ge "$MEM_HI" ] && return
  local sh=$(awk '$1=="Shmem:" {printf "%.0f",$2/1024; exit}' /proc/meminfo 2>/dev/null)
  local top=$(ps -eo rss,comm --sort=-rss 2>/dev/null | head -3 | awk '{printf "%s:%.0fM,",$2,$1/1024}')
  echo "$(date '+%m-%d %H:%M:%S') avail=${av}M shmem=${sh}M top=${top}" >> "$MEM_LOG" 2>/dev/null
}

# MEM_GUARD: 内存兜底 —— 在「断网」发生之前就把进程换掉。
# 昨晚实测（cs80-memmon.log 12-01 21:56）：host.py 的 RSS 涨到 1.1GB，
# 1.8GB 的机器只剩 46MB 可用，内核网络缓冲区拿不到内存 → 整机断网，
# 拔网线没用、只有重启才能恢复。等 ping 不通再救就晚了（那时页面和 SSH
# 都已经连不上），所以在内存见底之前动手。
# 只重启 host（cs80-panel），不动整机、不动其他服务；连续 2 次（4 分钟）确认才动手。
mem_guard() {
  local av=$(awk '/MemAvailable/ {printf "%.0f",$2/1024}' /proc/meminfo 2>/dev/null)
  [ -z "$av" ] && return 0
  if [ "$av" -ge "$MEM_LOW" ]; then
    rm -f "$MEM_STATE"
    return 0
  fi
  local n=$(cat "$MEM_STATE" 2>/dev/null || echo 0)
  n=$((n + 1))
  echo "$n" > "$MEM_STATE"
  log "内存告警 $n/$MEM_FAIL_N：avail=${av}M $(awk '/Shmem:/ {printf "shmem=%.0fM",$2/1024; exit}' /proc/meminfo 2>/dev/null) load=$(cat /proc/loadavg 2>/dev/null)"
  [ "$n" -lt "$MEM_FAIL_N" ] && return 0

  log "可用内存连续 ${n} 次低于 ${MEM_LOW}M，重启 host（不动整机）"
  systemctl restart cs80-panel >/dev/null 2>&1
  sleep 6
  # 实测 host 重启后 kiosk 不会自己重连，必须一起拉起来，否则屏幕停在旧画面
  systemctl restart cs80-kiosk >/dev/null 2>&1
  sleep 5
  local av2=$(awk '/MemAvailable/ {printf "%.0f",$2/1024}' /proc/meminfo 2>/dev/null)
  log "重启后 avail=${av2:-?}M"
  rm -f "$MEM_STATE"
  return 0
}

# 开机宽限：记录系统启动时间，GRACE 秒内不动作
[ -f "$BOOT_T" ] || date +%s > "$BOOT_T"
NOW=$(date +%s); BOOT=$(cat "$BOOT_T" 2>/dev/null || echo "$NOW")
[ $((NOW - BOOT)) -lt "$GRACE" ] && exit 0

# MEM_GUARD: 先看内存，再看网络 —— 内存见底时 ping 往往已经不通，那时再救就晚了
mem_guard

# AUTO_AP_PATCH: 热点状态下，外网好了就关热点；还没好就安静等待，别反复切芯片
if ap_running; then
  if eth_has_net; then
    stop_ap_now
    rm -f "$STATE"
    exit 0
  fi
  exit 0
fi

# 自动探测网关/网卡
[ -z "$GW" ] && GW=$(ip route 2>/dev/null | awk '/^default via/ {print $3; exit}')
[ -z "$IFACE" ] && IFACE=$(ip route 2>/dev/null | awk '/^default via/ {print $5; exit}')

ping_ok() {
  [ -z "$GW" ] && return 1
  ping -c "$PING_N" -W 2 "$GW" >/dev/null 2>&1
}

if ping_ok; then
  rm -f "$STATE"          # 通了就清零失败计数
  memmon                  # MEMMON_PATCH: 内存吃紧时记趋势
  exit 0
fi

# 连续失败计数
FAILS=$(cat "$STATE" 2>/dev/null || echo 0)
FAILS=$((FAILS + 1))
echo "$FAILS" > "$STATE"
[ "$FAILS" -lt "$FAIL_N" ] && { log "第 $FAILS/$FAIL_N 次不通，观察中"; exit 0; }

# 确认断了：先留现场
log "网关 ${GW:-无} 连续 $FAILS 次不通（网卡 ${IFACE:-?}），现场："
log "  内存: $(awk '/MemAvailable/ {printf "available=%.0fMB ",$2/1024} /Shmem/ {printf "shmem=%.0fMB",$2/1024}' /proc/meminfo 2>/dev/null)"
log "  网卡: $(ip -br addr 2>/dev/null | tr '\n' ';')"
log "  load: $(cat /proc/loadavg 2>/dev/null)"

# AUTO_AP_PATCH: 先开热点兜底。成功就不用重启，手机立刻能连上盒子。
if [ "$AUTO_AP" = "1" ] && start_ap_now; then
  rm -f "$STATE"
  log "断网已由热点兜底，跳过 networking 重启 / reboot"
  exit 0
fi

# 热点起不来才走原来的轻量尝试（几秒，万一有用就不用重启）
log "轻量尝试: 重启 networking 服务"
/etc/init.d/networking restart >/dev/null 2>&1 || systemctl restart networking >/dev/null 2>&1
sleep 5
if ping_ok; then
  rm -f "$STATE"
  log "恢复成功（网络服务重启）"
  exit 0
fi

# 实测唯一有效：重启
if [ "$ENABLE_REBOOT" = "1" ]; then
  log "仍未恢复，执行 reboot（内存耗尽时只有重启有效）"
  sync
  reboot
else
  log "未恢复；ENABLE_REBOOT=0，只记录不重启"
fi
