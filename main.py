from fastapi import FastAPI
from fastapi.responses import HTMLResponse

app = FastAPI(title="Cab Radar")

HTML = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Cab Radar</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
        body {
            font-family: Arial, sans-serif;
            max-width: 700px;
            margin: 40px auto;
            padding: 20px;
            background: #f7f7f7;
        }
        h1 {
            margin-bottom: 10px;
        }
        p {
            color: #333;
        }
        .grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 12px;
            margin-top: 20px;
        }
        button {
            font-size: 18px;
            padding: 18px;
            border: none;
            border-radius: 10px;
            cursor: pointer;
            background: #111;
            color: white;
        }
        button:hover {
            opacity: 0.9;
        }
        #status {
            margin-top: 20px;
            padding: 12px;
            background: white;
            border-radius: 10px;
            min-height: 24px;
        }
    </style>
</head>
<body>
    <h1>Cab Radar</h1>
    <p>Driver input screen</p>

    <div class="grid">
        <button onclick="sendEvent('picked_up_fare')">Picked up fare</button>
        <button onclick="sendEvent('no_fares_here')">No fares here</button>
        <button onclick="sendEvent('rank_full')">Rank full</button>
        <button onclick="sendEvent('rank_empty')">Rank empty</button>
    </div>

    <div id="status">Ready</div>

    <script>
        async function sendEvent(eventName) {
            const status = document.getElementById("status");
            status.innerText = "Sending...";

            try {
                const res = await fetch("/event", {
                    method: "POST",
                    headers: {"Content-Type": "application/json"},
                    body: JSON.stringify({event: eventName})
                });

                const data = await res.json();
                status.innerText = data.message;
            } catch (err) {
                status.innerText = "Error sending event";
            }
        }
    </script>
</body>
</html>
"""

@app.get("/", response_class=HTMLResponse)
def home():
    return HTML

@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/event")
def event(payload: dict):
    event_name = payload.get("event", "unknown")
    return {
        "status": "received",
        "message": f"Recorded: {event_name}"
    }
