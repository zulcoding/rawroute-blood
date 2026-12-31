import concurrent.futures, json, statistics, subprocess, sys, time, urllib.request, urllib.error
BASE="http://127.0.0.1:18084"
def call(path, key=None, body=None, headers=None):
    h={"content-type":"application/json"}
    if key: h["authorization"]="Bearer "+key
    if headers: h.update(headers)
    req=urllib.request.Request(BASE+path, data=json.dumps(body).encode() if body is not None else None, headers=h, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as r: return r.status, dict(r.headers), r.read().decode()
    except urllib.error.HTTPError as e: return e.code, dict(e.headers), e.read().decode()
print("live", call("/api/live"))
print("models-ok", call("/v1/models","sk-blood-dev"))
print("models-bad", call("/v1/models","nope"))
print("resp-bad", call("/v1/responses","nope",{"model":"gpt-6.2-sol","input":"x","stream":True}))
s,h,b=call("/v1/responses","sk-blood-dev",{"model":"gpt-6.2-sol","input":"x","stream":True},{"cookie":"session=secret","x-forwarded-for":"1.2.3.4"})
print("resp-ok",s,b[:160])
print("chat-ok",call("/v1/chat/completions","sk-blood-dev",{"model":"gpt-6.2-sol","messages":[],"stream":True})[0])
for i in range(6):
    print("low",i,call("/v1/responses","sk-blood-low",{"model":"gpt-6.2-sol","input":"x","stream":True})[:1], call("/v1/responses","sk-blood-low",{"model":"gpt-6.2-sol","input":"x","stream":True})[0] if False else "")
print("flush",call("/api/flush"))
def one(_):
    t0=time.perf_counter()
    s,h,b=call("/v1/responses","sk-blood-dev",{"model":"gpt-6.2-sol","input":"bench","stream":True})
    assert s==200 and "response.completed" in b,(s,b[:200])
    return (time.perf_counter()-t0)*1000
def pct(xs,p): xs=sorted(xs); return xs[min(len(xs)-1,int(len(xs)*p/100))]
for c in [1,1,10,50]:
    t0=time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(c) as ex: lat=list(ex.map(one,range(1000)))
    print(json.dumps({"c":c,"rps":round(1000/(time.perf_counter()-t0),1),"p50":round(pct(lat,50),3),"p95":round(pct(lat,95),3),"p99":round(pct(lat,99),3),"max":round(max(lat),3)}))
print("flush2",call("/api/flush"))
