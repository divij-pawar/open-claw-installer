import os
import subprocess
import sys
import time
import threading
import shutil
import stat
import webbrowser
import socket
import json

def remove_readonly(func, path, excinfo):
    """Clear the read-only bit and retry the removal."""
    os.chmod(path, stat.S_IWRITE)
    func(path)

def wait_for_port(port, host='localhost', timeout=60.0):
    """Wait until the port starts accepting TCP connections."""
    start_time = time.perf_counter()
    while True:
        try:
            with socket.create_connection((host, port), timeout=1.0):
                return True
        except OSError:
            time.sleep(1)
            if time.perf_counter() - start_time >= timeout:
                return False

def spinner_task(stop_event):
    spinner = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
    idx = 0
    while not stop_event.is_set():
        sys.stdout.write(f"\r{spinner[idx]} Building OpenClaw Engine (may take 2-5 mins)...")
        sys.stdout.flush()
        idx = (idx + 1) % len(spinner)
        time.sleep(0.1)

def deploy():
    print("🦞 OpenClaw: One-Click Local Deploy")
    print("-" * 35)

    base_path = os.path.abspath(".")
    config_dir = os.path.join(base_path, ".openclaw")
    workspace_dir = os.path.join(base_path, "workspace")
    launcher_name = os.path.basename(__file__)

    # Create persistent directories if they don't exist
    for d in [config_dir, workspace_dir]:
        if not os.path.exists(d):
            os.makedirs(d)

    # 1. Clone Source
    if not os.path.exists("package.json"):
        print("📥 Source code missing. Cloning OpenClaw...")
        if os.path.exists("temp_repo"):
            shutil.rmtree("temp_repo", onerror=remove_readonly)
        
        subprocess.run(["git", "clone", "https://github.com/openclaw/openclaw.git", "temp_repo"])
        
        protected_files = ["docker-compose.yml", "launcher.py",".gitignore"]
        
        for item in os.listdir("temp_repo"):
            if item == ".git": continue 
            
            if item in protected_files: continue
            
            src, dst = os.path.join("temp_repo", item), os.path.join(".", item)
            if os.path.exists(dst):
                if os.path.isdir(dst): shutil.rmtree(dst, onerror=remove_readonly)
                else: os.remove(dst)
            shutil.move(src, dst)
        shutil.rmtree("temp_repo", onerror=remove_readonly)

    # 2. Setup Environment
    custom_env = os.environ.copy()
    token = os.environ.get("OPENCLAW_GATEWAY_TOKEN", "ChangeMe123!")
    custom_env.update({
        "OPENCLAW_CONFIG_DIR": config_dir,
        "OPENCLAW_WORKSPACE_DIR": workspace_dir,
        "OPENCLAW_DEFAULT_MODEL": "google/gemini-1.5-pro",
        "OPENCLAW_GATEWAY_TOKEN": token,
        "COMPOSE_CONVERT_WINDOWS_PATHS": "1",
        "DOCKER_DEFAULT_PLATFORM": "linux/amd64",
        "CLAUDE_AI_SESSION_KEY": "",
        "CLAUDE_WEB_SESSION_KEY": "",
        "CLAUDE_WEB_COOKIE": ""
    })

    # 3. Build and Start
    stop_spinner = threading.Event()
    spinner_thread = threading.Thread(target=spinner_task, args=(stop_spinner,))
    
    try:
        spinner_thread.start()
        # Atomic build and start
        result = subprocess.run(
            ["docker", "compose", "up", "-d", "--build"], 
            env=custom_env, 
            capture_output=True, 
            text=True
        )
        
        if result.returncode != 0:
            stop_spinner.set()
            print(f"\n❌ Docker Setup Failed!\n{result.stderr}")
            return
            
    finally:
        stop_spinner.set()
        if spinner_thread.is_alive():
            spinner_thread.join()

    # 4. Wait for Gateway
    print("\n⏳ Waiting for Gateway to initialize...")
    wait_for_port(18789)

    # 5. Interactive Configuration
    print("\n🛠️  Running OpenClaw Configuration Wizard...")
    subprocess.run(["docker", "exec", "-it", "openclaw-gateway", "node", "dist/index.js", "onboard"])

    # 6. Smart Hook Cleanup
    print("\n🔍 Optimizing hooks for your provider...")
    config_file = os.path.join(config_dir, "openclaw.json")
    is_anthropic = False
    
    if os.path.exists(config_file):
        try:
            with open(config_file, 'r') as f:
                config_data = json.load(f)
                primary = config_data.get("agents", {}).get("defaults", {}).get("model", {}).get("primary", "")
                if "anthropic" in primary.lower():
                    is_anthropic = True
        except:
            pass

    if not is_anthropic:
        print("🧹 Gemini/Other detected. Disabling buggy session-memory hook...")
        subprocess.run(["docker", "exec", "openclaw-gateway", "node", "dist/index.js", "hooks", "disable", "session-memory"], capture_output=True)
        subprocess.run(["docker", "restart", "openclaw-gateway"], capture_output=True)
        wait_for_port(18789)

    # 7. Final Handshake
    url = f"http://localhost:18789?token={token}"
    print(f"\n🚀 Launching Dashboard...")
    webbrowser.open(url)
    
    print("⏳ Detecting and authorizing browser...")
    time.sleep(5) # Give the browser a second to hit the server
    
    try:
        # Get the list of devices in JSON format
        result = subprocess.run(
            ["docker", "exec", "openclaw-gateway", "node", "dist/index.js", "devices", "list", "--json"],
            capture_output=True, text=True
        )
        
        devices = json.loads(result.stdout)
        # Find any device that isn't approved yet
        for dev in devices:
            if dev.get("status") != "approved":
                dev_id = dev.get("id")
                print(f"🔓 Authorizing device: {dev_id}")
                subprocess.run(["docker", "exec", "openclaw-gateway", "node", "dist/index.js", "devices", "approve", dev_id])
                
    except Exception as e:
        print("⚠️  Auto-approval failed. You may need to refresh the page.")

    # 8. --- NEW: CLEANUP STEP ---
    print("\n🧹 Cleaning up build files...")
    # Files/Folders we MUST keep for the app to function next time
    keep_items = [".openclaw", "workspace", "docker-compose.yml", "Dockerfile", launcher_name,".git",".env",".gitignore"]
    
    for item in os.listdir(base_path):
        if item not in keep_items:
            item_path = os.path.join(base_path, item)
            try:
                if os.path.isdir(item_path):
                    shutil.rmtree(item_path, onerror=remove_readonly)
                else:
                    os.remove(item_path)
            except Exception as e:
                # Silently ignore files that are currently "in use" by Docker
                pass

    print("✅ System ready and folder cleaned!")
    print(f"📍 Access here: {url}")
    print("-" * 35)
    
    input("Press Enter to close this window...")

if __name__ == "__main__":
    deploy()