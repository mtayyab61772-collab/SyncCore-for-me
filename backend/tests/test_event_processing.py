from app.api.events import PhaseOneEventRequest
from app.services.event_bus import ROUTES, event_kind


def test_phase_one_routes_are_separated_and_generic_records_have_a_shared_route():
    assert ROUTES == {
        "product": "product.events",
        "inventory": "inventory.events",
        "order": "order.events",
        "fulfillment": "fulfillment.events",
        "record": "record.events",
    }


def test_provider_neutral_business_entities_route_to_generic_record_queue():
    assert event_kind({
        "event_type": "contact.updated",
        "entity_type": "contact",
    }) == "record"
    assert event_kind({
        "event_type": "company.created",
        "entity_type": "company",
    }) == "record"
    assert event_kind({
        "event_type": "product.updated",
        "entity_type": "product",
    }) == "product"


def test_generic_record_routing_requires_a_matching_entity_type():
    try:
        event_kind({"event_type": "customer.test"})
    except ValueError:
        return
    raise AssertionError("Generic routes must require a declared entity type.")


def test_test_event_request_defaults_to_order_test():
    request = PhaseOneEventRequest()
    assert request.event_type == "order.test"
    assert request.simulate_failure is False


def test_test_event_request_rejects_unknown_queue_type():
    try:
        PhaseOneEventRequest(event_type="customer.test")
    except Exception:
        return
    raise AssertionError("Unsupported test event types must be rejected")