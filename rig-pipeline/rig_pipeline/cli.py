"""Installed API entry point; numerical workers run in their own interpreter."""

import argparse


def main():
    parser = argparse.ArgumentParser(prog="rig-pipeline")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8008)
    args = parser.parse_args()
    import uvicorn

    uvicorn.run("rig_pipeline.api:app", host=args.host, port=args.port)
