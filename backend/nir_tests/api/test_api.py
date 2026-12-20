
import pytest
import pytest_asyncio

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from core.config import Config
from db.base import Base, get_session
from main import get_application


@pytest_asyncio.fixture
async def client():
    if Config.DB_NAME not in ("github_actions", "test_fastapi"):
        pytest.skip("A dedicated test database is required")

    engine = create_async_engine(
        Config.DB_CONFIG,
        poolclass=NullPool,
        future=True,
    )

    session_factory = sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async def override_session():
        async with session_factory() as session:
            yield session

    app = get_application()
    app.dependency_overrides[get_session] = override_session

    try:
        transport = ASGITransport(
            app=app,
            raise_app_exceptions=False,
        )

        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as test_client:
            yield test_client

    finally:
        app.dependency_overrides.clear()

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)

        await engine.dispose()


async def register(client, email, is_company=False):
    response = await client.post(
        "/users/",
        json={
            "email": email,
            "password": "TestPassword123",
            "confirmed_password": "TestPassword123",
            "is_company": is_company,
        },
    )

    assert response.status_code == 200
    return response.json()


async def login(client, email):
    response = await client.post(
        "/auth/login",
        data={
            "username": email,
            "password": "TestPassword123",
        },
    )

    assert response.status_code == 200
    assert "access_token" in response.json()


def vacancy_data():
    return {
        "email": "employer@test.com",
        "title": "Python Developer",
        "description": "Backend development",
        "salary_from": 50000,
        "salary_to": 100000,
        "category": "IT",
    }


async def create_vacancy(client):
    await register(
        client, "employer@test.com", is_company=True
    )
    await login(client, "employer@test.com")

    response = await client.post(
        "/vacancies/", json=vacancy_data()
    )

    assert response.status_code == 200

    return response.json()


async def test_register_login_and_profile(client):
    await register(client, "applicant@test.com")
    await login(client, "applicant@test.com")

    response = await client.get("/users/me")

    assert response.status_code == 200
    assert response.json()["email"] == "applicant@test.com"


async def test_login_with_wrong_password(client):
    await register(client, "applicant@test.com")

    response = await client.post(
        "/auth/login",
        data={
            "username": "applicant@test.com",
            "password": "WrongPassword",
        },
    )

    assert response.status_code == 401


async def test_anonymous_profile_access(client):
    response = await client.get("/users/me")

    assert response.status_code == 401


async def test_applicant_cannot_create_vacancy(client):
    await register(client, "applicant@test.com")
    await login(client, "applicant@test.com")

    response = await client.post(
        "/vacancies/", json=vacancy_data()
    )

    assert response.status_code == 401


async def test_create_and_read_vacancy(client):
    vacancy = await create_vacancy(client)

    response = await client.get(
        f"/vacancies/{vacancy['id']}"
    )

    assert response.status_code == 200
    assert response.json()["title"] == "Python Developer"
    assert response.json()["salary_from"] == 50000


async def test_archive_hides_vacancy(client):
    vacancy = await create_vacancy(client)

    response = await client.delete(
        f"/vacancies/{vacancy['id']}"
    )

    assert response.status_code == 200

    response = await client.get("/vacancies/")

    assert response.status_code == 200
    assert response.json()["total"] == 0


async def test_application_flow(client):
    vacancy = await create_vacancy(client)

    await register(client, "applicant@test.com")
    await login(client, "applicant@test.com")

    response = await client.post(
        f"/vacancies/{vacancy['id']}/apply"
    )

    assert response.status_code == 200

    await login(client, "employer@test.com")

    response = await client.get(
        f"/vacancies/{vacancy['id']}/apply"
    )

    assert response.status_code == 200

    applicants = response.json()["appliers"]

    assert len(applicants) == 1
    assert applicants[0]["email"] == "applicant@test.com"


async def test_update_another_employer_vacancy(client):
    vacancy = await create_vacancy(client)

    await register(
        client, "another@test.com", is_company=True
    )
    await login(client, "another@test.com")

    response = await client.put(
        f"/vacancies/{vacancy['id']}",
        json={"title": "Unauthorized update"},
    )

    assert response.status_code == 403


async def test_nonexistent_vacancy(client):
    response = await client.get("/vacancies/999999")

    assert response.status_code == 404


@pytest.mark.parametrize(
    "minimum, maximum",
    [(0, 100000), (50000, 50000)],
)
async def test_invalid_salary(client, minimum, maximum):
    await register(
        client, "employer@test.com", is_company=True
    )
    await login(client, "employer@test.com")

    data = vacancy_data()
    data["salary_from"] = minimum
    data["salary_to"] = maximum

    response = await client.post(
        "/vacancies/", json=data
    )

    assert response.status_code == 422
