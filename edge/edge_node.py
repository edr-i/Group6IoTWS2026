"""
1. Reduce: power readings -> energy per outlet per hour (kWh)
2. Decide: outlet in standby band for >2 h while the room is empty -> waste flag
3. Act: doesn't switch, publishes the waste flag -> agent then proposes turning it off
4. Store & forward: Edge decides what goes in (privacy transforms), then Network takes over
"""

import argparse
import json
import math
import random
import sqlite3
import threading
import time

import paho.mqtt.client as mqtt

# Input validation (Lecture Security notes, step 3)
MAX_BYTES = 128                                  
SCHEMA = {'node_id': str, 'power_w': float, 'timestamp': float}    
W_MIN, W_MAX = 0.0, 20.0                      
MAX_SKEW_S = 300 # timestamp within 5 minutes of now


def validate(raw: bytes) -> dict:
    """Return the reading as a dict with exactly the expected fields, or raise."""
    if len(raw) > MAX_BYTES:
        raise ValueError(f'payload too large: {len(raw)} bytes')
    try:
        d = json.loads(raw)
    except ValueError:
        raise ValueError('not JSON')
    
    if not isinstance(d, dict):
        raise ValueError(f'not an object: {type(d).__name__}')
    
    if set(d) != set(SCHEMA):
        raise ValueError(f'unexpected fields: {sorted(d)}')
    
    for k, typ in SCHEMA.items():
        ok = (isinstance(d[k], (int, float)) and not isinstance(d[k], bool)
              if typ is float else isinstance(d[k], typ))
        if not ok:
            raise ValueError(f'field {k}: expected {typ.__name__}')
    
    if not W_MIN <= d['power_w'] <= W_MAX:
        raise ValueError(f"power {d['power_w']} outside {W_MIN}..{W_MAX}")
    
    t = float(d['timestamp'])
    if abs(t - time.time()) > MAX_SKEW_S:
        skew = int(abs(t - time.time()))
        raise ValueError(f"timestamp {d['timestamp']} is {skew} s from now")
    
    return {'node_id': str(d['node_id']), 'power_w': float(d['power_w']), 'timestamp': t}  



# 1. Reduce: turning power readings that come every couple of seconds into one number per outlet per hour
MAX_GAP_S = 60   # pause longer than this = data missing
outlets = {}     # node_id -> data about that outlet
lock = threading.Lock()   # paho's thread and the main loop both use outlets


def add_reading(outlet, w, ts):
    """Add one validated reading to the outlet's energy total for this hour."""
    o = outlets.get(outlet)

    # first reading from this outlet
    if o is None:
        outlets[outlet] = {'last_ts': ts, 'last_w': w, 'wh': 0.0, 'n': 1, 'gaps': 0}
        return

    # same message twice, or an older one arriving late
    if ts <= o['last_ts']:
        return

    time_diff = ts - o['last_ts']
    if time_diff > MAX_GAP_S:
        o['gaps'] += 1
    else:
        o['wh'] += (o['last_w'] + w) / 2 * time_diff / 3600   # trapezoid, seconds -> hours

    o['n'] += 1
    o['last_ts'] = ts
    o['last_w'] = w


def end_of_period(db, client, start_hour, period):
    """Save and publish one row per outlet for the hour that just ended, then reset the counters."""
    bench_wh = 0.0
    with lock:
        for node, o in outlets.items():
            bench_wh += o['wh']
            db.execute('INSERT INTO energy VALUES (?, ?, ?, ?, ?)',
                       (node, int(start_hour), o['wh'], o['n'], o['gaps']))
            summary = {'node': node, 'start_hour': int(start_hour),
                       'energy_wh': round(o['wh'], 4), 'n': o['n'], 'gaps': o['gaps']}
            client.publish(f'edge/energy/{node}', json.dumps(summary), qos=1, retain=True)
            print(f"{node}: {summary['energy_wh']} Wh, {o['n']} readings, {o['gaps']} gaps", flush=True)
            o['wh'], o['n'], o['gaps'] = 0.0, 0, 0   # keep last_ts and last_w
    publish_uplink(db, client, start_hour, period, bench_wh)
    db.commit()


# 2. Decide: outlet in the standby band for too long -> waste flag on edge/waste/<outlet>
STANDBY_MIN_W, STANDBY_MAX_W = 0.2, 2.0
standby = {}     # node_id -> {'last_active': ts of last reading outside the band, 'waste': flag}

def check_waste(client, outlet, w, ts, waste_after_s):
    s = standby.get(outlet)
    if s is None:
        s = standby[outlet] = {'last_active': ts, 'waste': False}

    in_band = STANDBY_MIN_W <= w <= STANDBY_MAX_W
    if not in_band:
        s['last_active'] = ts

    # TODO: also require the room to be empty (PIR), once the presence topic is agreed
    waste = in_band and ts - s['last_active'] > waste_after_s

    if waste != s['waste']:
        s['waste'] = waste
        flag = {'node': outlet, 'waste': waste, 'since': int(s['last_active']),
                'power_w': w, 'ts': int(ts)}
        client.publish(f'edge/waste/{outlet}', json.dumps(flag), qos=1, retain=True)
        print(f"{outlet}: waste {'ON' if waste else 'off'} ({w} W)", flush=True)


# 4. Store & forward: only private data goes to edge/uplink (Security notes 4.3-4.5)
# minimise: one number per bench per period, can't tell exactly when someone was working
# perturb: Laplace noise, scale = sensitivity / epsilon, drawn once per period
BENCH = 'bench1'
EPSILON = 1.0
MAX_LOAD_W = 12.0   # biggest load one person can switch on (12 V fan)

def laplace(scale):
    """Laplace noise, from Security notes 4.5."""
    u = random.random() - 0.5
    return -scale * math.copysign(1, u) * math.log(1 - 2 * abs(u))


def publish_uplink(db, client, start, period, true_wh):
    sensitivity = MAX_LOAD_W * period / 3600       # Wh: 12 W x 0.25 h = 3 Wh for 15 min
    published_wh = true_wh + laplace(sensitivity / EPSILON)
    db.execute('INSERT INTO uplink VALUES (?, ?, ?)', (int(start), true_wh, published_wh))
    msg = {'bench': BENCH, 'start': int(start), 'period_s': period,
           'energy_wh': round(published_wh, 2)}
    client.publish('edge/uplink', json.dumps(msg), qos=1, retain=False)
    print(f'uplink: {BENCH} true {true_wh:.3f} Wh, published {published_wh:.3f} Wh', flush=True)


def main():
    ap = argparse.ArgumentParser(description='Group 6 edge node')
    ap.add_argument('--broker', default='localhost')
    ap.add_argument('--period', type=int, default=900, help='seconds per row (15 min), e.g. 60 for testing')
    ap.add_argument('--db', default='edge.db')
    ap.add_argument('--waste-after', type=int, default=7200, help='seconds in standby before the waste flag, e.g. 60 for testing')
    args = ap.parse_args()

    # init DB
    db = sqlite3.connect(args.db)
    db.execute('''CREATE TABLE IF NOT EXISTS energy (
                      node       TEXT,
                      start_hour INTEGER,
                      energy_wh  REAL,
                      n          INTEGER,
                      gaps       INTEGER
                  )''')
    db.execute('''CREATE TABLE IF NOT EXISTS uplink (
                      start        INTEGER,
                      true_wh      REAL,
                      published_wh REAL
                  )''')

    # paho calls this after every (re)connect
    def on_connect(client, userdata, flags, reason_code, properties):
        print(f'connected to {args.broker}: {reason_code}', flush=True)
        client.subscribe('lab/bench/+/power', qos=0)

    # paho calls this for every message
    def on_message(client, userdata, msg):
        outlet = msg.topic.split('/')[-2] # lab/bench/<outlet>/power
        try:
            r = validate(msg.payload)
            if r['node_id'] != outlet:
                raise ValueError(f"node_id {r['node_id']} sent on topic of {outlet}")
        except ValueError as e:
            print(f'rejected {msg.topic}: {e}', flush=True)
            return
        with lock:
            add_reading(outlet, r['power_w'], r['timestamp'])
            check_waste(client, outlet, r['power_w'], r['timestamp'], args.waste_after)

    # init MQTT
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='edge-node')
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect_async(args.broker, 1883, keepalive=30)   # keeps retrying if broker is down
    client.loop_start() # paho's own thread
    print(f'edge node: lab/bench/+/power -> edge/energy/<outlet>, every {args.period} s', flush=True)

    # hourly loop; periods start on whole hours (or whole minutes with --period 60)
    start = time.time() // args.period * args.period
    try:
        while True:
            end = start + args.period
            time.sleep(max(0, end - time.time()))
            end_of_period(db, client, start, args.period)
            start = end
    except KeyboardInterrupt:
        end_of_period(db, client, start, args.period) # save the unfinished period too
    finally:
        client.loop_stop()
        client.disconnect()
        db.close()


if __name__ == '__main__':
    main()
