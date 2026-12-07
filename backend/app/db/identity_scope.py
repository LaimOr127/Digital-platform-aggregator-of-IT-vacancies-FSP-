"""Transaction-local lookup constraints for identity RLS policies."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

_READ_SCOPE = text("SELECT current_setting('app.external_identity_scope', true)")
_WRITE_SCOPE = text("SELECT set_config('app.external_identity_scope', :scope, true)")


@asynccontextmanager
async def identity_scope(session: AsyncSession, **scope: str) -> AsyncIterator[None]:
    if session.get_bind().dialect.name != "postgresql":
        yield
        return
    previous = await session.scalar(_READ_SCOPE)
    await session.execute(_WRITE_SCOPE, {"scope": json.dumps(scope)})
    failed = False
    try:
        yield
    except DBAPIError:
        failed = True
        raise
    finally:
        # PostgreSQL clears local settings on rollback of a failed transaction.
        if session.is_active and not failed:
            await session.execute(_WRITE_SCOPE, {"scope": previous or ""})
