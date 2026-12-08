"""One-off probe: which live sources are reachable from a cloud runner, and record a sample."""
import asyncio, gzip, json, sys, time, urllib.request
import websockets

SYMS = ["btcusdt", "ethusdt", "solusdt", "bnbusdt", "xrpusdt"]

async def binance(seconds):
    url = "wss://data-stream.binance.vision/stream?streams=" + "/".join(f"{s}@aggTrade" for s in SYMS)
    n = 0
    with gzip.open("binance_sample.jsonl.gz", "wt") as f:
        async with websockets.connect(url) as ws:
            end = time.time() + seconds
            while time.time() < end:
                msg = await asyncio.wait_for(ws.recv(), 30)
                f.write(msg + "\n"); n += 1
    print("binance messages", n)

async def coinbase(seconds):
    url = "wss://ws-feed.exchange.coinbase.com"
    n = 0
    async with websockets.connect(url) as ws:
        await ws.send(json.dumps({"type": "subscribe", "product_ids": ["BTC-USD", "ETH-USD"], "channels": ["matches"]}))
        end = time.time() + seconds
        while time.time() < end:
            msg = await asyncio.wait_for(ws.recv(), 30); n += 1
            if n == 3: print("coinbase sample", msg[:300])
    print("coinbase messages", n)

def bnm():
    req = urllib.request.Request("https://api.bnm.gov.my/public/exchange-rate/USD",
                                 headers={"Accept": "application/vnd.BNM.API.v1+json", "User-Agent": "crypto-stream-pipeline"})
    print("bnm", urllib.request.urlopen(req, timeout=30).read()[:500])

async def main():
    secs = int(sys.argv[1])
    for name, coro in [("coinbase", coinbase(20)), ("binance", binance(secs))]:
        try:
            await coro
        except Exception as e:
            print(name, "FAILED", repr(e))
    try:
        bnm()
    except Exception as e:
        print("bnm FAILED", repr(e))

asyncio.run(main())
