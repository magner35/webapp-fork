"""Wrapper: reads vars from JSON file, calls patch_serial.patch_exe."""
import json, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# import the patcher from the skill
sys.path.insert(0, os.environ.get("ZK_HOME", r"C:\Users\user\.zcode") + r"\skills\owen-logic")
import patch_serial

def main():
    src, dst, vars_file = sys.argv[1], sys.argv[2], sys.argv[3]
    with open(vars_file, encoding="utf-8") as f:
        pairs = [line.strip() for line in f if line.strip() and "=" in line]
    sets = {}
    for p in pairs:
        k, v = p.split("=", 1)
        sets[k] = v
    patch_serial.patch_exe(src, dst, sets)

if __name__ == "__main__":
    main()
