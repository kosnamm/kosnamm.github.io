"""A bounded, stdlib-only load generator. Start the Go server first."""
import argparse
import math
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor


def request(url):
    start = time.perf_counter()
    with urllib.request.urlopen(url, timeout=10) as response:
        response.read()
    return (time.perf_counter() - start) * 1000


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--path', choices=['cache', 'report'], default='report')
    parser.add_argument('--requests', type=int, default=200)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    if args.requests <= 0 or args.workers <= 0:
        parser.error('requests and workers must be positive')
    url = f'http://127.0.0.1:8080/{args.path}'
    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        samples = sorted(pool.map(lambda _: request(url), range(args.requests)))
    seconds = time.perf_counter() - start
    p95 = samples[math.ceil(len(samples) * 0.95) - 1]
    print(f'n={len(samples)} concurrency={args.workers} seconds={seconds:.2f} '
          f'rps={len(samples)/seconds:.2f} p95_ms={p95:.2f}')


if __name__ == '__main__':
    main()
