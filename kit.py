# 入口。中身は scripts/kit.py（使い方は README.md）
import os, sys, runpy
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts"))
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts", "kit.py"), run_name="__main__")
