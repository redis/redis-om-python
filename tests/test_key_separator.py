import abc
from unittest import mock

import pytest

from aredis_om import Field, HashModel, JsonModel, Migrator, RedisModelError
from aredis_om.model.migrations.data.builtin.datetime_migration import (
    DatetimeFieldDetector,
)
from aredis_om.redisvl import get_redisvl_index, to_redisvl_schema

from .conftest import py_test_mark_asyncio


def test_default_key_and_index_names() -> None:
    class Customer(HashModel):
        class Meta:
            model_key_prefix = "customers"

    assert Customer.make_primary_key("us:1") == ":customers:us:1"
    assert Customer._meta.index_name == ":customers:index"


def test_inherited_separator_and_explicit_overrides() -> None:
    class Base(HashModel, abc.ABC):
        class Meta:
            global_key_prefix = "{shop}"
            key_separator = "::"

    class Customer(Base, index=True):
        name: str = Field(index=True)

        class Meta:
            model_key_prefix = "customers"

    class Order(Base):
        class Meta:
            model_key_prefix = "/orders/"
            key_separator = "/"
            primary_key_pattern = "id:{pk}"
            index_name = "custom-index"

    assert Customer.make_primary_key("us:1") == "{shop}::customers::us:1"
    assert Customer._meta.index_name == "{shop}::customers::index"
    assert "PREFIX 1 {shop}::customers:: SCHEMA" in Customer.redisearch_schema()
    assert to_redisvl_schema(Customer).index.key_separator == "::"
    assert Order.make_primary_key("us/1") == "{shop}/orders/id:us/1"
    assert Order._meta.index_name == "custom-index"


def test_only_complete_separators_are_stripped() -> None:
    class Part(HashModel):
        class Meta:
            global_key_prefix = "a-"
            model_key_prefix = "->parts->"
            key_separator = "->"

    assert Part.make_primary_key("->1") == "a-->parts->->1"


@pytest.mark.parametrize("separator", ["", " ", 42])
def test_invalid_key_separator(separator: object) -> None:
    with pytest.raises(RedisModelError, match="key_separator"):

        class InvalidModel(HashModel):
            class Meta:
                key_separator = separator


@py_test_mark_asyncio
async def test_hash_keys_with_literal_glob_separator(key_prefix, redis) -> None:
    class Customer(HashModel, index=True):
        name: str

        class Meta:
            database = redis
            global_key_prefix = key_prefix
            model_key_prefix = "customer"
            key_separator = "*"

    customer = Customer(pk="us*1", name="Ada")
    await customer.save()
    await redis.hset(f"{key_prefix}:customer:other", "name", "Grace")

    assert await redis.exists(f"{key_prefix}*customer*us*1")
    assert (await Customer.get("us*1")).name == "Ada"
    assert [pk async for pk in await Customer.all_pks()] == ["us*1"]
    await Customer.delete("us*1")
    assert not await redis.exists(f"{key_prefix}*customer*us*1")


@py_test_mark_asyncio
async def test_json_keys_with_custom_separator(key_prefix, redis) -> None:
    modules = {module["name"] for module in await redis.module_list()}
    if not {"ReJSON", "search"} <= modules:
        pytest.skip("Requires RedisJSON and RediSearch")

    class Order(JsonModel, index=True):
        name: str = Field(index=True)

        class Meta:
            database = redis
            global_key_prefix = key_prefix
            model_key_prefix = "orders"
            key_separator = "/"

    await Migrator(conn=redis).run()
    order = Order(pk="us:1", name="book")
    await order.save()
    assert await redis.exists(f"{key_prefix}/orders/us:1")
    assert [pk async for pk in await Order.all_pks()] == ["us:1"]
    assert get_redisvl_index(Order).key("us:1") == order.key()
    assert await Order.find().count() == 1


@py_test_mark_asyncio
async def test_datetime_detector_uses_model_index_name() -> None:
    class Event(HashModel):
        class Meta:
            global_key_prefix = "events"
            model_key_prefix = "event"
            key_separator = "/"

    conn = mock.AsyncMock()
    await DatetimeFieldDetector(conn).check_for_schema_mismatches([Event])
    conn.execute_command.assert_called_once_with("FT.INFO", "events/event/index")
