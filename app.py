from flask import Flask, render_template, request, jsonify
import requests
import math
import logging
import time
import threading

app = Flask(__name__)

logging.basicConfig(level=logging.INFO)

HEADERS = {
    "User-Agent": "PARKNEX/1.0 educational parking finder"
}

AREAS = {
    "Sitabuldi": (21.1458, 79.0882),
    "Dharampeth": (21.1408, 79.0615),
    "Sadar": (21.1585, 79.0820),
    "Dattawadi": (21.1280, 79.0730),
    "Manish Nagar": (21.0880, 79.0610),
    "Wardha Road": (21.1050, 79.0740),
    "Hingna": (21.1080, 78.9990),
    "Nandanvan": (21.1430, 79.1190),
    "Mankapur": (21.1830, 79.0770),
    "Medical Square": (21.1340, 79.0980),
    "Laxmi Nagar": (21.1230, 79.0620),
    "Civil Lines": (21.1530, 79.0710)
}

OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter"
]

LAT_MIN, LAT_MAX = 21.00, 21.25
LON_MIN, LON_MAX = 78.85, 79.25

CACHE_SECONDS = 600

parking_cache = {}
cache_lock = threading.Lock()


def in_nagpur(lat, lon):
    return (
        LAT_MIN <= lat <= LAT_MAX
        and LON_MIN <= lon <= LON_MAX
    )


def distance_km(a, b, c, d):
    r = 6371

    p1 = math.radians(a)
    p2 = math.radians(c)

    dp = math.radians(c - a)
    dl = math.radians(d - b)

    x = (
        math.sin(dp / 2) ** 2
        + math.cos(p1) * math.cos(p2)
        * math.sin(dl / 2) ** 2
    )

    return 2 * r * math.asin(math.sqrt(x))


def get_cached(key):
    with cache_lock:
        entry = parking_cache.get(key)

        if entry and time.time() - entry["time"] < CACHE_SECONDS:
            return entry["data"]

    return None


def save_cache(key, data):
    with cache_lock:
        parking_cache[key] = {
            "time": time.time(),
            "data": data
        }


@app.route("/")
def home():
    return render_template(
        "index.html",
        areas=list(AREAS.keys())
    )


@app.route("/api/geocode")
def geocode():

    q = request.args.get("q", "").strip()

    if not q:
        return jsonify({
            "error": "Enter a location"
        }), 400

    for name, coords in AREAS.items():

        if q.lower() == name.lower():
            return jsonify({
                "name": name,
                "lat": coords[0],
                "lon": coords[1]
            })

    query = (
        q if "nagpur" in q.lower()
        else q + ", Nagpur, Maharashtra, India"
    )

    try:

        response = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": query,
                "format": "jsonv2",
                "limit": 5,
                "countrycodes": "in",
                "viewbox": "78.85,21.25,79.25,21.00",
                "bounded": 1
            },
            headers=HEADERS,
            timeout=15
        )

        response.raise_for_status()

        for place in response.json():

            lat = float(place["lat"])
            lon = float(place["lon"])

            if in_nagpur(lat, lon):

                return jsonify({
                    "name": place.get("display_name", q),
                    "lat": lat,
                    "lon": lon
                })

    except requests.RequestException as e:

        app.logger.warning(
            "Geocoding failed: %s", e
        )

    return jsonify({
        "error": "Location not found inside supported Nagpur area."
    }), 404


@app.route("/api/parking")
def parking():

    try:

        lat = float(request.args["lat"])
        lon = float(request.args["lon"])

        radius = max(
            500,
            min(
                int(request.args.get("radius", 2500)),
                5000
            )
        )

        if not in_nagpur(lat, lon):

            return jsonify({
                "error": "PARKNEX currently supports Nagpur only."
            }), 400

    except (ValueError, KeyError):

        return jsonify({
            "error": "Invalid coordinates"
        }), 400

    cache_key = (
        round(lat, 3),
        round(lon, 3),
        radius
    )

    cached = get_cached(cache_key)

    if cached:

        return jsonify({
            "parking": cached,
            "count": len(cached),
            "source": "OpenStreetMap",
            "cached": True,
            "fallback": False
        })

    query = f"""
    [out:json][timeout:20];
    (
      node(around:{radius},{lat},{lon})["amenity"="parking"];
      way(around:{radius},{lat},{lon})["amenity"="parking"];
      relation(around:{radius},{lat},{lon})["amenity"="parking"];
    );
    out center tags;
    """

    errors = []

    for server in OVERPASS:

        for attempt in range(2):

            try:

                response = requests.post(
                    server,
                    data={"data": query},
                    headers=HEADERS,
                    timeout=30
                )

                response.raise_for_status()

                elements = response.json().get(
                    "elements", []
                )

                spots = []

                for item in elements:

                    tags = item.get("tags", {})

                    if item["type"] == "node":

                        p_lat = item.get("lat")
                        p_lon = item.get("lon")

                    else:

                        center = item.get("center", {})

                        p_lat = center.get("lat")
                        p_lon = center.get("lon")

                    if p_lat is None or p_lon is None:
                        continue

                    p_lat = float(p_lat)
                    p_lon = float(p_lon)

                    if not in_nagpur(p_lat, p_lon):
                        continue

                    dist = distance_km(
                        lat,
                        lon,
                        p_lat,
                        p_lon
                    )

                    spots.append({

                        "name": tags.get(
                            "name",
                            "Mapped Parking"
                        ),

                        "lat": p_lat,
                        "lon": p_lon,

                        "distance": round(dist, 2),

                        "access": tags.get(
                            "access",
                            "Not specified"
                        ),

                        "fee": tags.get(
                            "fee",
                            "Not specified"
                        ),

                        "type": tags.get(
                            "parking",
                            "Not specified"
                        )
                    })

                spots.sort(
                    key=lambda x: x["distance"]
                )

                result = spots[:50]

                if result:
                    save_cache(cache_key, result)

                return jsonify({

                    "parking": result,

                    "count": len(result),

                    "source": "OpenStreetMap",

                    "cached": False,

                    "fallback": len(result) == 0,

                    "message": (
                        "Mapped parking found."
                        if result
                        else "No mapped parking records found in this area."
                    )
                })

            except requests.RequestException as e:

                error_message = str(e)[:250]

                errors.append({
                    "server": server,
                    "attempt": attempt + 1,
                    "error": error_message
                })

                app.logger.warning(
                    "Parking server failed: %s",
                    error_message
                )

                if attempt == 0:
                    time.sleep(1)

            except ValueError as e:

                errors.append({
                    "server": server,
                    "attempt": attempt + 1,
                    "error": "Invalid response: " + str(e)[:200]
                })

                break

    app.logger.error(
        "All parking sources failed: %s",
        errors
    )

    return jsonify({

        "parking": [],

        "count": 0,

        "source": None,

        "cached": False,

        "fallback": True,

        "message": "All parking data sources failed.",

        "errors": errors

    }), 503


if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=5000,
        debug=False
    )