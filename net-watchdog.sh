#!/bin/sh
# CS80 电视盒子 · 网络看门狗
#
# 背景：盒子放一晚上后网络掉线，拔插网线没用、必须重启。
# 说明问题不在 DHCP/链路层（否则拔插能好），怀疑是内存泄漏拖垮网络子系统：
#   Chromium Shmem 泄漏 → 可用内存见底 → 内核网络缓冲区/进程拿不到资源 → 断网。
#   重启清空内存 → 恢复。所以本看门狗最终手段是 reboot。
#
# 策略：
#   1. ping 网关，通则退出（99.9% 的情况，零开销）
#   2. 不通 → 先把现场信息写进日志（内存、网卡、进程），供事后确认根因
#   3. 轻量试一次网络服务重启（几秒，万一有用）
#   4. 还不行 → reboot（这是实测唯一有效的手段）
#
# 防误判：
#   - 连续 FAIL_N 次才动作，避免偶发丢包就重启
#   - 开机后宽限 GRACE 秒，避免 DHCP 还没拿到地址就误判
#
# 安装：
#   cp net-watchdog.sh /usr/local/bin/net-watchdog.sh
#   chmod +x /usr/local/bin/net-watchdog.sh
#   echo '*/2 * * * * root /usr/local/bin/net-watchdog.sh >> /var/log/net-watchdog.log 2>&1' >> /etc/crontab
#   systemctl restart cron
set -u

GW=${NET_GW:-}
IFACE=${NET_IFACE:-}
PING_N=${PING_N:-3}
FAIL_N=${FAIL_N:-2}       # 连续几次不通才动作（每2分钟一次 → 约4分钟）
GRACE=${GRACE:-180}       # 开机后宽限秒数
STATE=/tmp/net-watchdog-fails
BOOT_T=/tmp/net-watchdog-boot
ENABLE_REBOOT=${ENABLE_REBOOT:-1}   # 设 0 则只记录不重启（调试用）
FAIL_LOG=/var/log/net-watchdog.log

log() { echo "$(date '+%m-%d %H:%M:%S') net-watchdog: $*" >> "$FAIL_LOG" 2>/dev/null; }

# 开机宽限：记录系统启动时间，GRACE 秒内不动作
[ -f "$BOOT_T" ] || date +%s > "$BOOT_T"
NOW=$(date +%s); BOOT=$(cat "$BOOT_T" 2>/dev/null || echo "$NOW")
[ $((NOW - BOOT)) -lt "$GRACE" ] && exit 0

# 自动探测网关/网卡
[ -z "$GW" ] && GW=$(ip route 2>/dev/null | awk '/^default via/ {print $3; exit}')
[ -z "$IFACE" ] && IFACE=$(ip route 2>/dev/null | awk '/^default via/ {print $5; exit}')
[ -z "$GW" ] && { log "拿不到网关，跳过（可能还没联网）"; exit 0; }

ping_ok() { ping -c "$PING_N" -W 2 "$GW" >/dev/null 2>&1; }

if ping_ok; then
  rm -f "$STATE"          # 通了就清零失败计数
  exit 0
fi

# 连续失败计数
FAILS=$(cat "$STATE" 2>/dev/null || echo 0)
FAILS=$((FAILS + 1))
echo "$FAILS" > "$STATE"
[ "$FAILS" -lt "$FAIL_N" ] && { log "第 $FAILS/$FAIL_N 次不通，观察中"; exit 0; }

# 确认断了：先留现场
log "网关 $GW 连续 $FAILS 次不通（网卡 ${IFACE:-?}），现场："
log "  内存: $(awk '/MemAvailable/ {printf "available=%.0fMB ",$2/1024} /Shmem/ {printf "shmem=%.0fMB",$2/1024}' /proc/meminfo 2>/dev/null)"
log "  网卡: $(ip -br addr 2>/dev/null | tr '\n' ';')"
log "  load: $(cat /proc/loadavg 2>/dev/null)"

# 轻量试一次（几秒，万一有用就不用重启）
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
