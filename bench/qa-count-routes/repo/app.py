from framework import route


@route("/health")
def health():
    return "ok"


@route("/orders")
def list_orders():
    return []


@route("/orders/<int:order_id>")
def get_order(order_id):
    return {"id": order_id}


# @route("/admin")  -- disabled until auth lands
def admin():
    return "nope"


@route("/metrics")
def metrics():
    return "route counts and other stats"
