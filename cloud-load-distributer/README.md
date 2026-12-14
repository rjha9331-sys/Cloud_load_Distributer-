# Intelligent Cloud Load Distributer with Real-Time Monitoring

Python (Flask) + SQLite based load distributer with health monitoring, admin dashboard and performance reports.

## Features
- Round Robin and Least Connections algorithms (switch live from the top bar)
- Automatic health check of every backend (every 5 sec, all servers checked in parallel)
- Unhealthy servers are skipped automatically and rejoin when they recover
- Admin login (salted password hash, lock for 60 s after 5 wrong attempts), change password from Settings
- Dashboard: live KPIs, traffic chart, per-server load bars, requests per server, response time, recent requests
- Servers page: add / remove backends with status, response time, active connections, totals
- Reports page: per-server performance report (requests, avg/max latency, 5xx errors, error rate) + CSV download
- Health log page: latest health checks of every backend
- "Send test traffic" button to generate 50 requests through the balancer for demos
- Request logs and health logs are stored in SQLite and trimmed automatically

## Project Structure
```
app.py             -> Admin dashboard, APIs, /lb/ proxy entry point (port 8000)
balancer.py        -> Algorithms, health monitor, request forwarding
db.py              -> SQLite database (admins, servers, request_logs, health_logs)
backend_server.py  -> Sample backend web server (run on ports 5001, 5002, ...)
templates/         -> login.html, dashboard.html
static/css/        -> base.css, login.css, dashboard.css
static/js/         -> login.js, dashboard.js
static/vendor/     -> chart.umd.js (Chart.js, bundled so charts work offline)
```

Default admin login: **admin / admin123**. Change it in **Settings -> Change password** before real use.
The session key is generated automatically (saved in `.secret_key`), or set the `LB_SECRET_KEY` environment variable.

### Login says "Wrong username or password"?
1. The database file `lb.db` now always lives **next to `app.py`**, no matter which folder you start Python from. An old `lb.db` created elsewhere is ignored (you can delete it).
2. Still locked out (for example you changed the password and forgot it)? Stop the app and run:
   ```bash
   python app.py --reset-admin              # username admin, password admin123
   python app.py --reset-admin MyNewPass1   # username admin, password MyNewPass1
   ```
3. After 5 wrong attempts the login pauses for 60 seconds. Wait, or restart the app.

---

## Run Locally (test first)

```bash
pip install -r requirements.txt

# 3 terminals for backend servers
python backend_server.py 5001
python backend_server.py 5002
python backend_server.py 5003

# 4th terminal: load distributer
python app.py
```

1. Open http://localhost:8000 and sign in (`admin` / `admin123`).
2. Add servers: `http://127.0.0.1:5001`, `5002`, `5003`.
3. Send traffic: press **Send test traffic** on the dashboard, or run `for i in $(seq 1 30); do curl -s localhost:8000/lb/ ; echo; done`
4. Stop one backend (Ctrl+C) and see it turn **unhealthy** on the dashboard.

---

## AWS Deployment Steps (EC2 based)

### Architecture
```
Users -> Load Distributer EC2 (Flask app.py, port 8000)
              |-> Backend EC2 #1 (port 5001)
              |-> Backend EC2 #2 (port 5001)
              |-> Backend EC2 #3 (port 5001)
```

### Step 1: AWS account & region
1. Login to AWS Console -> choose a region (e.g. **Asia Pacific (Mumbai) ap-south-1**).
2. Use Free Tier eligible instance type: **t2.micro / t3.micro**.

### Step 2: Create Security Groups (EC2 -> Security Groups)
**lb-sg** (for load distributer):
| Type | Port | Source |
|---|---|---|
| SSH | 22 | My IP |
| Custom TCP | 8000 | 0.0.0.0/0 |

**backend-sg** (for backend servers):
| Type | Port | Source |
|---|---|---|
| SSH | 22 | My IP |
| Custom TCP | 5001 | **lb-sg** (select the security group, not an IP) |

This way backends are reachable only from the load distributer.

### Step 3: Launch 3 Backend EC2 instances
1. EC2 -> Launch instance -> Name: `backend-1`
2. AMI: **Ubuntu Server 22.04 LTS**, type: t2.micro
3. Key pair: create new (`lb-key.pem`) and download it
4. Security group: `backend-sg`
5. Number of instances: 3 (or launch one by one and name them backend-1/2/3)

### Step 4: Launch 1 Load Distributer EC2 instance
Same as above, name `lb-server`, security group `lb-sg`.

### Step 5: Setup each Backend server
```bash
ssh -i lb-key.pem ubuntu@<BACKEND_PUBLIC_IP>

sudo apt update && sudo apt install -y python3-pip python3-venv
mkdir app && cd app
```
Copy `backend_server.py` and `requirements.txt` from your PC:
```bash
scp -i lb-key.pem backend_server.py requirements.txt ubuntu@<BACKEND_PUBLIC_IP>:~/app/
```
Then on the server:
```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
nohup python backend_server.py 5001 > backend.log 2>&1 &
curl localhost:5001/health      # should show {"status":"ok"}
```
Repeat for all 3 backends.

### Step 6: Setup the Load Distributer server
```bash
scp -i lb-key.pem -r app.py balancer.py db.py requirements.txt templates static ubuntu@<LB_PUBLIC_IP>:~/app/
ssh -i lb-key.pem ubuntu@<LB_PUBLIC_IP>

sudo apt update && sudo apt install -y python3-pip python3-venv
cd app && python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
nohup python app.py > lb.log 2>&1 &
```

### Step 7: Add backends in the dashboard
1. Open `http://<LB_PUBLIC_IP>:8000` -> login `admin / admin123`.
2. Add each backend using its **Private IP** (same VPC, faster and free):
   `http://<BACKEND_PRIVATE_IP>:5001`
3. All three should show **healthy**.

### Step 8: Test
```bash
for i in $(seq 1 30); do curl -s http://<LB_PUBLIC_IP>:8000/lb/ ; echo; done
```
Response `port` / `host` will change as requests are distributed. Dashboard charts update live.

Failover test: `EC2 -> backend-2 -> Instance state -> Stop`. Within ~5 sec it turns unhealthy and traffic goes only to the remaining servers. Start it again and it recovers automatically.

### Step 9: Make it run permanently (systemd)
On the LB server create `/etc/systemd/system/lb.service`:
```ini
[Unit]
Description=Cloud Load Distributer
After=network.target

[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/app
ExecStart=/home/ubuntu/app/venv/bin/python app.py
Restart=always

[Install]
WantedBy=multi-user.target
```
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now lb
```
Do the same on backends (`ExecStart=... backend_server.py 5001`).

### Step 10: Optional AWS extras (to add in report/viva)
- **CloudWatch**: view CPU/network metrics of instances (EC2 -> Monitoring tab) and compare with your dashboard.
- **Elastic IP**: give the LB a fixed public IP.
- **AWS ELB (ALB)**: show comparison between your custom load distributer and AWS Application Load Distributer.
- **Auto Scaling Group**: auto-add backend instances under high load.

### Cost / cleanup
Free tier covers about 750 hours/month of t2.micro in total, so 4 instances running 24x7 will exceed it. Stop or **terminate** all instances when your demo is done and release unused Elastic IPs.

## Security Notes
- Change the default admin password (Settings page). The secret key is generated automatically.
- Do not open backend ports to the world; use `backend-sg` as shown.
- Use HTTPS (Nginx + Let's Encrypt) for production.
