def login_operator(client):
    client.headers["X-Nowcast"] = "workbench"
    action = "setup" if client.get("/api/auth/session").json()["setup"] else "login"
    client.post("/api/auth/"+action, json={"username":"operator","password":"testing-only-123"}).raise_for_status()
