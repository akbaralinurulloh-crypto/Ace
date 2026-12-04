"""Agentlar ofisi ulanishi: ruxsat, holat, suhbat va shaxsiy ma’lumot chiqmasligi."""
import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bot.office import Office, build_app, office_settings
from tests.fakes import CLIENT, TODAY, World

TOKEN = "sinov-" + "x" * 30
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PERSONAL = ("TESTOV", "SINOV", "AA1234567", "901112233", "1990")


def office_for(world):
    return Office(world.repo, world.store, lambda: TODAY)


def test_settings_are_off_without_token_and_local_by_default():
    assert office_settings({}) is None
    local = office_settings({"OFFICE_TOKEN": TOKEN, "PORT": "3000"})
    assert (local.host, local.port) == ("127.0.0.1", 8771)
    hosted = office_settings({"OFFICE_TOKEN": TOKEN, "PORT": "3000", "RAILWAY_ENVIRONMENT": "production"})
    assert (hosted.host, hosted.port) == ("0.0.0.0", 3000)
    without_port = office_settings({"OFFICE_TOKEN": TOKEN, "RAILWAY_ENVIRONMENT_ID": "x"})
    assert (without_port.host, without_port.port) == ("0.0.0.0", 8771)
    with pytest.raises(ValueError):
        office_settings({"OFFICE_TOKEN": "qisqa"})


def test_requests_without_the_right_token_are_refused():
    async def scenario():
        async with TestClient(TestServer(build_app(office_for(World()), TOKEN))) as client:
            for headers in ({}, {"Authorization": "Bearer boshqa"}):
                assert (await client.get("/office/v1/status", headers=headers)).status == 401
                response = await client.post("/office/v1/chat", json={"text": "holat"}, headers=headers)
                assert response.status == 401
            assert (await client.get("/office/v1/status", headers=AUTH)).status == 200

    asyncio.run(scenario())


def test_status_and_chat_use_real_data_without_personal_details():
    async def scenario():
        world = World()
        await world.to_summary(CLIENT)
        await world.press(CLIENT, "Tasdiqlash")
        await world.to_payment(CLIENT, phone="+998901112233")
        writes = world.backend.writes
        office = office_for(world)
        await office.refresh_flights()
        async with TestClient(TestServer(build_app(office, TOKEN))) as client:
            status = await (await client.get("/office/v1/status", headers=AUTH)).json()
            replies = {}
            for text in ("holat", "reyslar", "arizalar", "hisobot", "komissiya", "tekshir", "qalampir"):
                response = await client.post("/office/v1/chat", json={"text": text}, headers=AUTH)
                replies[text] = (await response.json())["reply"]
            empty = await client.post("/office/v1/chat", json={"text": " "}, headers=AUTH)
            assert empty.status == 400
        assert status["counts"]["done"] == 1 and status["done_today"] == 1
        assert status["flights"][0]["count"] == 1
        assert status["stats"]["clients"] == 1 and status["stats"]["paid"] == 500
        assert status["stats"]["debt"] == 700 and status["stats"]["sources"] == [{"name": "Agent", "count": 1}]
        assert "1 ta mijoz" in replies["reyslar"]
        assert "Jami mijozlar: 1" in replies["hisobot"]
        assert "Tugallanmagan arizalar: 1" in replies["arizalar"]
        assert "tushunmadim" in replies["qalampir"]
        assert world.backend.writes == writes  # ofis jadvalga yozmaydi
        everything = json.dumps([status, replies], ensure_ascii=False)
        assert not [value for value in PERSONAL if value in everything]

    asyncio.run(scenario())


def test_sheet_outage_is_reported_not_raised():
    async def scenario():
        world = World()
        world.backend.down = True
        office = office_for(world)
        await office.refresh_flights()
        assert office.status()["flights"] is None and office.status()["flights_error"]
        assert "⚠️" in await office.chat("hisobot")

    asyncio.run(scenario())
