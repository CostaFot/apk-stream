# Runs inside the sandbox (/root/cpu.sh): machine-wide CPU over N seconds from /proc/stat, in cores; plus RSS of the session's processes
N=${1:-10}
read -r _ a1 b1 c1 d1 e1 f1 g1 h1 _ < /proc/stat
sleep $N
read -r _ a2 b2 c2 d2 e2 f2 g2 h2 _ < /proc/stat
busy=$(( (a2+b2+c2+f2+g2+h2) - (a1+b1+c1+f1+g1+h1) )); idle=$(( (d2+e2) - (d1+e1) ))
python3 -c "print(f'cpu {$busy/($busy+$idle)*$(nproc):.2f} cores of $(nproc)')"
ps -eo rss,comm | awk '/droidsim|android-cli|Xvfb|python3|ffmpeg/{s+=$1; print} END{printf "session RSS %.0f MB\n", s/1024}'
free -m | awk '/Mem:/{print "mem used", $3, "MB of", $2}'
