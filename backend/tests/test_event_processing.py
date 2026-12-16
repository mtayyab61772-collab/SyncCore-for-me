[Reading 25 lines from start (total: 25 lines, 0 remaining)]

from app.api.events import PhaseOneEventRequest
from app.services.event_bus import ROUTES


def test_phase_one_routes_are_separated():
    assert ROUTES == {
        "product": "product.events",
        "inventory": "inventory.events",
        "order": "order.events",
        "fulfillment": "fulfillment.events",
    }


def test_test_event_request_defaults_to_order_test():
    request = PhaseOneEventRequest()
    assert request.event_type == "order.test"
    assert request.simulate_failure is False


def test_test_event_request_rejects_unknown_queue_type():
    try:
        PhaseOneEventRequest(event_type="customer.test")
    except Exception:
        return
    raise AssertionError("Unsupported event types must be rejected")
