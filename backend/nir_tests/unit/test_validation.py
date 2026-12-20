
import pytest

from fastapi import HTTPException
from pydantic import ValidationError

from schemas.job import JobCreate
from schemas.user import UserCreate
from core.security import hash_password, verify_password


def vacancy_data():
    return {
        "email": "company@test.com",
        "title": "Python Developer",
        "description": "Backend development",
        "salary_from": 50000,
        "salary_to": 100000,
        "category": "IT",
    }


def user_data():
    return {
        "email": "user@test.com",
        "password": "TestPassword123",
        "confirmed_password": "TestPassword123",
    }


def test_valid_vacancy():
    job = JobCreate(**vacancy_data())

    assert job.title == "Python Developer"
    assert job.salary_from == 50000
    assert job.salary_to == 100000


@pytest.mark.parametrize("salary", [0, -1, -50000])
def test_invalid_minimum_salary(salary):
    data = vacancy_data()
    data["salary_from"] = salary

    with pytest.raises((ValidationError, HTTPException)):
        JobCreate(**data)


@pytest.mark.parametrize("salary", [40000, 50000])
def test_invalid_salary_range(salary):
    data = vacancy_data()
    data["salary_to"] = salary

    with pytest.raises(HTTPException) as error:
        JobCreate(**data)

    assert error.value.status_code == 422


def test_empty_vacancy_title():
    data = vacancy_data()
    data["title"] = ""

    with pytest.raises(ValidationError):
        JobCreate(**data)


def test_numeric_vacancy_title():
    data = vacancy_data()
    data["title"] = "12345"

    with pytest.raises(HTTPException) as error:
        JobCreate(**data)

    assert error.value.status_code == 422


def test_valid_user():
    user = UserCreate(**user_data())

    assert user.email == "user@test.com"
    assert user.is_company is False


def test_invalid_user_email():
    data = user_data()
    data["email"] = "invalid_email"

    with pytest.raises(ValidationError):
        UserCreate(**data)


def test_short_password():
    data = user_data()
    data["password"] = "123"

    with pytest.raises(ValidationError):
        UserCreate(**data)


def test_password_confirmation_mismatch():
    data = user_data()
    data["confirmed_password"] = "DifferentPassword"

    with pytest.raises(ValidationError):
        UserCreate(**data)


def test_password_hashing():
    password = "TestPassword123"
    hashed = hash_password(password)

    assert hashed != password
    assert verify_password(password, hashed)


def test_incorrect_password():
    hashed = hash_password("TestPassword123")

    assert not verify_password("WrongPassword", hashed)
