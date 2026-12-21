# 100 s probe of the Docker VM clock vs the Windows host clock (throwaway --rm container from dynatune:local).
# Exit 0 if no backward offset step exceeds MAX_BACK (default 0.4 s, = the rtt_check acceptance rule), else exit 1.
import subprocess, time, os, sys
MAX_BACK = float(sys.argv[1]) if len(sys.argv) > 1 else 0.4
env = dict(os.environ, MSYS_NO_PATHCONV="1")
subprocess.run(["docker", "rm", "-f", "dt-clockprobe"], capture_output=True)
subprocess.run(["docker", "run", "-d", "--rm", "--name", "dt-clockprobe", "--entrypoint", "sleep", "dynatune:local", "130"],
               capture_output=True, check=True, env=env)
offs, start = [], time.monotonic()
try:
    while time.monotonic() - start < 100:
        h0 = time.time(); c = float(subprocess.run(["docker", "exec", "dt-clockprobe", "date", "+%s.%N"], capture_output=True, text=True).stdout); h1 = time.time()
        offs.append((time.monotonic() - start, c - (h0 + h1) / 2)); time.sleep(2.5)
finally:
    subprocess.run(["docker", "rm", "-f", "dt-clockprobe"], capture_output=True)
jumps = [(round(t, 1), round(b - a, 3)) for (_, a), (t, b) in zip(offs, offs[1:])]
big = [j for j in jumps if j[1] < -MAX_BACK]
back = [j for j in jumps if j[1] < -0.05]
drift = (offs[-1][1] - offs[0][1]) / (offs[-1][0] - offs[0][0])
print(f"samples={len(offs)} offset first={offs[0][1]:+.3f}s last={offs[-1][1]:+.3f}s drift={drift*100:+.3f}% max|jump|={max(abs(j) for _, j in jumps):.3f}s backward steps>0.05s={back} max backward={-min(j for _, j in jumps):.3f}s ; FAIL if any backward step > {MAX_BACK}s")
print("PROBE PASS" if not big else "PROBE FAIL")
sys.exit(0 if not big else 1)
