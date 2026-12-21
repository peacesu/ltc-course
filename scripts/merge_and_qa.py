#!/usr/bin/env python3
"""
相容層：保留原本 scripts/merge_and_qa.py 入口，自動導向多代理人管線 scripts/run_agents_pipeline.py
"""
from run_agents_pipeline import main

if __name__ == "__main__":
    raise SystemExit(main())
