
import pytest
import pytest_asyncio

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from core.config import Config
from core.security import verify_password
from db.base import Base
from db.models.jobs import Job
from db.models.users import User, association_table
from db.repositories.jobs import JobsService
from db.repositories.users import UsersService
from schemas.job import JobCreate, JobUpdate
from schemas.user import UserCreate


@pytest_asyncio.fixture
async def db():
    if Config.DB_NAME not in ("github_actions", "test_fastapi"):
        pytest.skip("A dedicated test database is required")

    engine = create_async_engine(
        Config.DB_CONFIG,
        poolclass=NullPool,
        future=True,
    )

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    try:
        async with session_factory() as session:
            yield session
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)

        await engine.dispose()


@pytest_asyncio.fixture
async def company(db):
    user = User(
        email="employer@test.com",
        is_company=True,
        is_active=True,
    )

    db.add(user)
    await db.commit()

    return user


@pytest_asyncio.fixture
async def vacancy(db, company):
    data = JobCreate(
        email="employer@test.com",
        title="Python Developer",
        description="Backend development",
        salary_from=50000,
        salary_to=100000,
        category="IT",
    )

    return await JobsService().create(data, company, db)


async def test_user_saved_to_database(db):
    data = UserCreate(
        email="applicant@test.com",
        password="TestPassword123",
        confirmed_password="TestPassword123",
    )

    user = await UsersService().create(data, db)

    result = await db.execute(
        select(User.email, User.hashed_password)
        .where(User.id == user.id)
    )

    email, hashed = result.one()

    assert email == "applicant@test.com"
    assert hashed != "TestPassword123"
    assert verify_password("TestPassword123", hashed)


async def test_duplicate_user_registration(db):
    data = UserCreate(
        email="applicant@test.com",
        password="TestPassword123",
        confirmed_password="TestPassword123",
    )

    service = UsersService()
    await service.create(data, db)

    with pytest.raises(HTTPException) as error:
        await service.create(data, db)

    assert error.value.status_code == 409

    result = await db.execute(
        select(User.id).where(User.email == data.email)
    )

    assert len(result.all()) == 1


async def test_vacancy_saved_with_owner(db, company, vacancy):
    result = await db.execute(
        select(Job.user_id, Job.title, Job.salary_from, Job.salary_to)
        .where(Job.id == vacancy.id)
    )

    owner_id, title, minimum, maximum = result.one()

    assert owner_id == company.id
    assert title == "Python Developer"
    assert minimum == 50000
    assert maximum == 100000


async def test_update_vacancy_in_database(db, company, vacancy):
    data = JobUpdate(title="Senior Developer")

    await JobsService().update(
        vacancy.id, data, company, db
    )

    result = await db.execute(
        select(Job.title).where(Job.id == vacancy.id)
    )

    assert result.scalar_one() == "Senior Developer"


async def test_archive_vacancy_in_database(db, company, vacancy):
    await JobsService().delete(vacancy.id, db, company)

    result = await db.execute(
        select(Job.is_active).where(Job.id == vacancy.id)
    )

    assert result.scalar_one() is False


async def test_application_saved_to_database(db, vacancy):
    applicant = User(
        email="applicant@test.com",
        is_company=False,
        is_active=True,
    )

    db.add(applicant)
    await db.commit()

    await JobsService().apply_to_vacancy(
        vacancy.id, applicant, db
    )

    result = await db.execute(
        select(association_table.c.user_id)
        .where(association_table.c.job_id == vacancy.id)
    )

    assert result.scalar_one() == applicant.id
