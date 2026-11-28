import asyncio

import pytest

from lifeline.services.sos import SosService


@pytest.mark.parametrize("ttl", [3, 4])
def test_sos_reaches_exactly_the_peers_within_ttl(wp8_network, ttl):
    async def scenario():
        h = wp8_network(5, ttl)
        h.line()
        services = [SosService(n, f, lambda: (31.25, -73.5)) for n, f in zip(h.nodes, h.floods)]
        sender = h.nodes[0].ctx.identity.node_id
        async with h.running():
            mid = services[0].start("é" * 32)
            assert services[0].start() == mid
            await h.advance(1)
            for hops, service in enumerate(services):
                state = service.latest(sender)
                if hops <= ttl:
                    assert (state.mid, state.latitude, state.longitude, state.note) == (
                        mid, 31.25, -73.5, "é" * 32
                    )
                else:
                    assert state is None

    asyncio.run(scenario())


def test_repeats_get_fresh_ids_and_cancel_stops_timer(wp8_network):
    async def scenario():
        h = wp8_network(2, 4)
        h.line()
        origin, peer = [SosService(n, f, lambda: (0, 0)) for n, f in zip(h.nodes, h.floods)]
        sender = h.nodes[0].ctx.identity.node_id
        async with h.running():
            with pytest.raises(ValueError, match="64"):
                origin.start("é" * 33)
            assert origin.latest(sender) is None
            origin.start()
            states = []
            for duration in (1, 15, 15):
                await h.advance(duration)
                states.append(peer.latest(sender))
            assert len({state.mid for state in states}) == 3
            assert states[0].seq_num < states[1].seq_num < states[2].seq_num
            await h.advance(10)  # The WP6 origin limiter currently applies to cancel.
            cancellation = origin.cancel()
            assert origin.cancel() is None
            await h.advance(20)
            assert peer.latest(sender).mid == cancellation
            assert peer.latest(sender).status == 1
        assert [e["status"] for e in h.events(0, "SOS_STATE")] == ["active"] * 3 + ["cancel"]
        assert all(e["reason"] != "RATE_LIMIT" for e in h.events(1, "DROP"))

    asyncio.run(scenario())
