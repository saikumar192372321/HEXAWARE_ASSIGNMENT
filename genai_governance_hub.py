"""Single-file console application for GenAI usage governance.

Run from the project root with: python genai_governance_hub.py
The SQL Server schema, seed data, report views, and settings remain in their
separate project files.
"""

from abc import ABC, abstractmethod
from configparser import ConfigParser, Error as ConfigError
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Iterator, NoReturn


# Exceptions
class GovernanceException(Exception):
    """Base exception for expected governance application errors."""


class UnapprovedModelException(GovernanceException):
    """Raised when an AI model is not approved for use."""


class UnapprovedPromptException(GovernanceException):
    """Raised when a prompt template is not approved for use."""


class BudgetExceededException(GovernanceException):
    """Raised when usage would exceed a department's monthly budget."""


class ResolutionRequiredException(GovernanceException):
    """Raised when a violation resolution note is empty."""


class RecordNotFoundException(GovernanceException):
    """Raised when a requested database record does not exist."""


class DatabaseConnectionException(GovernanceException):
    """Raised when a database connection or operation fails."""


class InvalidInputException(GovernanceException):
    """Raised when input is missing or invalid."""


# Domain entities
@dataclass(slots=True)
class Department:
    department_id: int | None
    name: str
    description: str | None = None
    is_active: bool = True


@dataclass(slots=True)
class User:
    user_id: int | None
    department_id: int
    full_name: str
    email: str
    role: str = "User"
    is_active: bool = True


@dataclass(slots=True)
class AIModel:
    ai_model_id: int | None
    model_name: str
    provider: str
    price_per_1000_tokens: Decimal
    approval_status: str = "Draft"
    is_active: bool = True


class PromptStatus(StrEnum):
    DRAFT = "Draft"
    IN_REVIEW = "InReview"
    APPROVED = "Approved"
    REJECTED = "Rejected"
    RETIRED = "Retired"


@dataclass(slots=True)
class PromptTemplate:
    prompt_template_id: int | None
    title: str
    prompt_text: str
    approval_status: PromptStatus
    created_by_user_id: int


@dataclass(slots=True)
class Tag:
    tag_id: int | None
    name: str
    description: str | None = None


@dataclass(slots=True)
class Budget:
    budget_id: int | None
    department_id: int
    month: date
    amount: Decimal
    created_by_user_id: int


@dataclass(slots=True)
class UsageEvent:
    usage_event_id: int | None
    user_id: int
    ai_model_id: int
    prompt_template_id: int
    tokens_used: int
    cost: Decimal
    event_at: datetime
    summary: str | None = None
    is_flagged: bool = False


@dataclass(slots=True)
class Violation:
    violation_id: int | None
    usage_event_id: int
    violation_type: str
    description: str
    status: str
    detected_at: datetime
    resolved_by_user_id: int | None = None
    resolved_at: datetime | None = None
    resolution_note: str | None = None


# Configuration and business rules
class PropertyReader:
    """Reads settings from config.ini beside this script."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = config_path or Path(__file__).resolve().parent / "config.ini"
        self._config = ConfigParser()
        try:
            loaded_files = self._config.read(self.config_path, encoding="utf-8")
        except ConfigError as exc:
            raise DatabaseConnectionException(
                f"Could not read configuration file {self.config_path}: {exc}"
            ) from exc
        if not loaded_files:
            raise DatabaseConnectionException(
                f"Configuration file was not found: {self.config_path}"
            )

    def get_required(self, section: str, option: str) -> str:
        if not self._config.has_option(section, option):
            raise DatabaseConnectionException(
                f"Missing configuration value [{section}] {option}."
            )
        value = self._config.get(section, option).strip()
        if not value:
            raise DatabaseConnectionException(
                f"Configuration value [{section}] {option} cannot be empty."
            )
        return value

    def get_optional(self, section: str, option: str, fallback: str) -> str:
        return self._config.get(section, option, fallback=fallback).strip()


MONEY_QUANTUM = Decimal("0.000001")
WARNING_THRESHOLD = Decimal("80")


def calculate_cost(tokens_used: int, price_per_1000_tokens: Decimal) -> Decimal:
    if isinstance(tokens_used, bool) or tokens_used <= 0:
        raise InvalidInputException("Tokens used must be a positive whole number.")
    if not isinstance(price_per_1000_tokens, Decimal) or price_per_1000_tokens < 0:
        raise InvalidInputException("Model price must be a non-negative Decimal.")
    return (
        Decimal(tokens_used) * price_per_1000_tokens / Decimal(1000)
    ).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def budget_utilization_percentage(spent: Decimal, budget: Decimal) -> Decimal:
    if budget <= 0:
        raise InvalidInputException("Budget amount must be greater than zero.")
    if spent < 0:
        raise InvalidInputException("Budget spend cannot be negative.")
    return (spent * Decimal(100) / budget).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def is_budget_warning(spent: Decimal, budget: Decimal) -> bool:
    return budget_utilization_percentage(spent, budget) >= WARNING_THRESHOLD


def ensure_budget_available(
    spent: Decimal, requested_cost: Decimal, budget: Decimal
) -> None:
    if requested_cost < 0:
        raise InvalidInputException("Usage cost cannot be negative.")
    if spent + requested_cost > budget:
        raise BudgetExceededException("The department monthly budget would be exceeded.")


def ensure_model_approved(status: str) -> None:
    if status != "Approved":
        raise UnapprovedModelException("Only approved AI models can be used.")


def ensure_prompt_approved(status: str) -> None:
    if status != "Approved":
        raise UnapprovedPromptException("Only approved prompt templates can be used.")


def ensure_resolution_note(note: str | None) -> str:
    cleaned = (note or "").strip()
    if not cleaned:
        raise ResolutionRequiredException("A resolution note is required.")
    return cleaned


def require_non_empty(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise InvalidInputException(f"{field_name} cannot be empty.")
    return cleaned


def transition_prompt_status(current: str, target: str) -> str:
    allowed_transitions = {
        "Draft": {"InReview"},
        "InReview": {"Approved", "Rejected"},
        "Rejected": {"Draft"},
        "Approved": {"Retired"},
        "Retired": set(),
    }
    if target not in allowed_transitions.get(current, set()):
        raise InvalidInputException(
            f"Prompt cannot move from {current!r} to {target!r}."
        )
    return target


def read_required(prompt: str, field_name: str) -> str:
    return require_non_empty(input(prompt), field_name)


def read_integer(prompt: str, field_name: str, minimum: int = 1) -> int:
    raw_value = read_required(prompt, field_name)
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise InvalidInputException(f"{field_name} must be a whole number.") from exc
    if value < minimum:
        raise InvalidInputException(f"{field_name} must be at least {minimum}.")
    return value


def read_decimal(
    prompt: str, field_name: str, minimum: Decimal = Decimal("0")
) -> Decimal:
    raw_value = read_required(prompt, field_name)
    try:
        value = Decimal(raw_value)
    except InvalidOperation as exc:
        raise InvalidInputException(
            f"{field_name} must be a valid decimal number."
        ) from exc
    if not value.is_finite() or value < minimum:
        raise InvalidInputException(f"{field_name} must be at least {minimum}.")
    return value


def read_date(prompt: str, field_name: str) -> date:
    raw_value = read_required(prompt, field_name)
    try:
        return date.fromisoformat(raw_value)
    except ValueError as exc:
        raise InvalidInputException(
            f"{field_name} must use YYYY-MM-DD format."
        ) from exc


# Database connection helpers
class SQLServerConnection:
    """Creates pyodbc connections using SQL_SERVER settings."""

    def __init__(self, properties: PropertyReader | None = None) -> None:
        self.properties = properties or PropertyReader()

    @contextmanager
    def connect(self) -> Iterator[Any]:
        try:
            import pyodbc
        except ImportError as exc:
            raise DatabaseConnectionException(
                "pyodbc is missing. Install dependencies with "
                "'python -m pip install -r requirements.txt'."
            ) from exc

        server = self.properties.get_required("SQL_SERVER", "server")
        database = self.properties.get_required("SQL_SERVER", "database")
        driver = self.properties.get_optional(
            "SQL_SERVER", "driver", "ODBC Driver 18 for SQL Server"
        )
        trusted = self.properties.get_optional(
            "SQL_SERVER", "trusted_connection", "yes"
        ).lower() in {"yes", "true", "1"}
        parts = [
            f"DRIVER={{{driver}}}",
            f"SERVER={server}",
            f"DATABASE={database}",
            "Encrypt=yes",
            "TrustServerCertificate=yes",
            "Connection Timeout=10",
        ]
        if trusted:
            parts.append("Trusted_Connection=yes")
        else:
            username = self.properties.get_required("SQL_SERVER", "username")
            password = self.properties.get_required("SQL_SERVER", "password")
            parts.extend((f"UID={username}", f"PWD={password}"))

        connection = None
        try:
            connection = pyodbc.connect(";".join(parts))
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SET ANSI_NULLS ON;
                    SET ANSI_PADDING ON;
                    SET ANSI_WARNINGS ON;
                    SET ARITHABORT ON;
                    SET CONCAT_NULL_YIELDS_NULL ON;
                    SET QUOTED_IDENTIFIER ON;
                    SET NUMERIC_ROUNDABORT OFF;
                    """
                )
            finally:
                cursor.close()
        except pyodbc.Error as exc:
            if connection is not None:
                connection.close()
            raise DatabaseConnectionException(
                f"SQL Server connection failed: {exc}"
            ) from exc

        try:
            yield connection
        finally:
            if connection is not None:
                connection.close()


class MongoConnection:
    """Opens the configured MongoDB database and closes its client safely."""

    def __init__(self, properties: PropertyReader | None = None) -> None:
        self.properties = properties or PropertyReader()

    @contextmanager
    def connect(self) -> Iterator[Any]:
        try:
            from pymongo import MongoClient
            from pymongo.errors import PyMongoError
        except ImportError as exc:
            raise DatabaseConnectionException(
                "pymongo is missing. Install dependencies with "
                "'python -m pip install -r requirements.txt'."
            ) from exc

        uri = self.properties.get_required("MONGODB", "uri")
        database_name = self.properties.get_required("MONGODB", "database")
        client = None
        try:
            client = MongoClient(uri, serverSelectionTimeoutMS=5000)
            client.admin.command("ping")
            yield client[database_name]
        except PyMongoError as exc:
            raise DatabaseConnectionException(f"MongoDB operation failed: {exc}") from exc
        finally:
            if client is not None:
                client.close()


class MongoActivityLog:
    """Stores and queries the application's write audit records."""

    COLLECTION_NAME = "activity_logs"

    def __init__(self, connection: MongoConnection | None = None) -> None:
        self.connection = connection or MongoConnection()

    def log_write(
        self,
        operation_name: str,
        related_record_id: int | str,
        performed_by_user: int | str | None,
        summary: str,
    ) -> None:
        document = {
            "operation_name": operation_name,
            "related_record_id": str(related_record_id),
            "performed_by_user": (
                str(performed_by_user) if performed_by_user is not None else "console"
            ),
            "timestamp": datetime.now(timezone.utc),
            "summary": summary,
        }
        with self.connection.connect() as database:
            database[self.COLLECTION_NAME].insert_one(document)

    def find_by_record_and_date_range(
        self,
        record_id: int | str,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[dict[str, Any]]:
        query: dict[str, Any] = {"related_record_id": str(record_id)}
        time_filter: dict[str, datetime] = {}
        if start_date is not None:
            time_filter["$gte"] = self._as_utc(start_date)
        if end_date is not None:
            time_filter["$lt"] = self._as_utc(end_date) + timedelta(days=1)
        if start_date is not None and end_date is not None:
            if self._as_utc(start_date) > self._as_utc(end_date):
                raise InvalidInputException("Start date must not be after end date.")
        if time_filter:
            query["timestamp"] = time_filter
        with self.connection.connect() as database:
            return list(
                database[self.COLLECTION_NAME]
                .find(query, {"_id": 0})
                .sort("timestamp", 1)
            )

    def count_by_operation(self) -> list[dict[str, Any]]:
        pipeline = [
            {"$group": {"_id": "$operation_name", "count": {"$sum": 1}}},
            {"$sort": {"_id": 1}},
        ]
        with self.connection.connect() as database:
            return list(database[self.COLLECTION_NAME].aggregate(pipeline))

    @staticmethod
    def _as_utc(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


# Service interface
class GovernanceServiceInterface(ABC):
    """Operations exposed to the console menu."""

    @abstractmethod
    def register_department(self, name: str, description: str | None = None) -> int:
        raise NotImplementedError

    @abstractmethod
    def register_user(
        self, department_id: int, full_name: str, email: str, role: str = "User"
    ) -> int:
        raise NotImplementedError

    @abstractmethod
    def register_ai_model(
        self, model_name: str, provider: str, price_per_1000_tokens: Decimal
    ) -> int:
        raise NotImplementedError

    @abstractmethod
    def set_department_monthly_budget(
        self, department_id: int, month: date, amount: Decimal, created_by_user_id: int
    ) -> int:
        raise NotImplementedError

    @abstractmethod
    def create_prompt_template(
        self, title: str, prompt_text: str, created_by_user_id: int
    ) -> int:
        raise NotImplementedError

    @abstractmethod
    def add_tags_to_prompt(self, prompt_template_id: int, tags: list[str]) -> None:
        raise NotImplementedError

    @abstractmethod
    def submit_prompt_for_review(self, prompt_template_id: int) -> None:
        raise NotImplementedError

    @abstractmethod
    def review_prompt(
        self, prompt_template_id: int, reviewer_user_id: int, approve: bool, note: str
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    def retire_prompt(
        self, prompt_template_id: int, reviewer_user_id: int, note: str
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    def get_approved_prompts(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def record_usage(
        self,
        user_id: int,
        ai_model_id: int,
        prompt_template_id: int,
        tokens_used: int,
        summary: str | None = None,
    ) -> tuple[int, bool]:
        raise NotImplementedError

    @abstractmethod
    def get_usage_history(self, department_id: int | None = None) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def detect_and_view_policy_violations(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def resolve_violation(
        self, violation_id: int, reviewer_user_id: int, resolution_note: str
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    def get_department_monthly_budget(
        self, department_id: int, month: date
    ) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def report_cost_per_department(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def report_most_used_prompts(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def report_violations_by_type(self) -> list[dict[str, Any]]:
        raise NotImplementedError


# SQL Server service implementation
class GovernanceService(GovernanceServiceInterface):
    """Implements governance operations with SQL Server and MongoDB."""

    def __init__(
        self,
        sql_connection: SQLServerConnection | None = None,
        activity_log: MongoActivityLog | None = None,
    ) -> None:
        self.sql_connection = sql_connection or SQLServerConnection()
        self.activity_log = activity_log or MongoActivityLog()

    def register_department(self, name: str, description: str | None = None) -> int:
        name = require_non_empty(name, "Department name")
        return self._insert(
            """
            INSERT INTO dbo.Department (DepartmentName, Description)
            OUTPUT INSERTED.DepartmentID
            VALUES (?, ?);
            """,
            (name, description),
            "register_department",
            "console",
            f"Registered department {name}.",
        )

    def register_user(
        self, department_id: int, full_name: str, email: str, role: str = "User"
    ) -> int:
        full_name = require_non_empty(full_name, "Full name")
        email = require_non_empty(email, "Email").lower()
        if "@" not in email or "." not in email.rsplit("@", 1)[-1]:
            raise InvalidInputException("Enter a valid email address.")
        if role not in {"Admin", "Reviewer", "User"}:
            raise InvalidInputException("Role must be Admin, Reviewer, or User.")
        return self._insert(
            """
            INSERT INTO dbo.Users (DepartmentID, FullName, Email, UserRole)
            OUTPUT INSERTED.UserID
            VALUES (?, ?, ?, ?);
            """,
            (department_id, full_name, email, role),
            "register_user",
            "console",
            f"Registered user {email}.",
        )

    def register_ai_model(
        self, model_name: str, provider: str, price_per_1000_tokens: Decimal
    ) -> int:
        model_name = require_non_empty(model_name, "Model name")
        provider = require_non_empty(provider, "Provider")
        self._validate_money(price_per_1000_tokens, "Model price", allow_zero=True)
        return self._insert(
            """
            INSERT INTO dbo.AI_Model
                (ModelName, Provider, PricePer1000Tokens, ApprovalStatus)
            OUTPUT INSERTED.AIModelID
            VALUES (?, ?, ?, N'Approved');
            """,
            (model_name, provider, price_per_1000_tokens),
            "register_ai_model",
            "console",
            f"Registered approved model {model_name} from {provider}.",
        )

    def set_department_monthly_budget(
        self, department_id: int, month: date, amount: Decimal, created_by_user_id: int
    ) -> int:
        if month.day != 1:
            raise InvalidInputException("Budget month must be the first day of a month.")
        self._validate_money(amount, "Budget amount", allow_zero=False)

        def action(cursor: Any) -> tuple[int, str]:
            cursor.execute(
                """
                SELECT BudgetID
                FROM dbo.Budget WITH (UPDLOCK, HOLDLOCK)
                WHERE DepartmentID = ? AND BudgetMonth = ?;
                """,
                department_id,
                month,
            )
            row = cursor.fetchone()
            if row is None:
                cursor.execute(
                    """
                    INSERT INTO dbo.Budget
                        (DepartmentID, BudgetMonth, BudgetAmount, CreatedByUserID)
                    OUTPUT INSERTED.BudgetID
                    VALUES (?, ?, ?, ?);
                    """,
                    department_id,
                    month,
                    amount,
                    created_by_user_id,
                )
                budget_id = int(cursor.fetchone()[0])
                operation = "set_department_budget"
            else:
                budget_id = int(row[0])
                cursor.execute(
                    """
                    UPDATE dbo.Budget
                    SET BudgetAmount = ?, CreatedByUserID = ?
                    WHERE BudgetID = ?;
                    """,
                    amount,
                    created_by_user_id,
                    budget_id,
                )
                operation = "update_department_budget"
            return budget_id, operation

        budget_id, operation = self._run_transaction(action)
        self._audit(operation, budget_id, created_by_user_id, f"Set budget to {amount}.")
        return budget_id

    def create_prompt_template(
        self, title: str, prompt_text: str, created_by_user_id: int
    ) -> int:
        title = require_non_empty(title, "Prompt title")
        prompt_text = require_non_empty(prompt_text, "Prompt text")
        return self._insert(
            """
            INSERT INTO dbo.Prompt_Template (Title, PromptText, CreatedByUserID)
            OUTPUT INSERTED.PromptTemplateID
            VALUES (?, ?, ?);
            """,
            (title, prompt_text, created_by_user_id),
            "create_prompt_template",
            created_by_user_id,
            f"Created prompt template {title}.",
        )

    def add_tags_to_prompt(self, prompt_template_id: int, tags: list[str]) -> None:
        cleaned_tags = list(dict.fromkeys(require_non_empty(tag, "Tag") for tag in tags))
        if not cleaned_tags:
            raise InvalidInputException("Add at least one tag.")

        def action(cursor: Any) -> None:
            cursor.execute(
                "SELECT Title FROM dbo.Prompt_Template WHERE PromptTemplateID = ?;",
                prompt_template_id,
            )
            if cursor.fetchone() is None:
                raise RecordNotFoundException("Prompt template was not found.")
            for tag_name in cleaned_tags:
                cursor.execute("SELECT TagID FROM dbo.Tag WHERE TagName = ?;", tag_name)
                tag = cursor.fetchone()
                if tag is None:
                    cursor.execute(
                        """
                        INSERT INTO dbo.Tag (TagName)
                        OUTPUT INSERTED.TagID
                        VALUES (?);
                        """,
                        tag_name,
                    )
                    tag_id = int(cursor.fetchone()[0])
                else:
                    tag_id = int(tag[0])
                cursor.execute(
                    """
                    IF NOT EXISTS
                    (
                        SELECT 1 FROM dbo.Prompt_Tag
                        WHERE PromptTemplateID = ? AND TagID = ?
                    )
                        INSERT INTO dbo.Prompt_Tag (PromptTemplateID, TagID)
                        VALUES (?, ?);
                    """,
                    prompt_template_id,
                    tag_id,
                    prompt_template_id,
                    tag_id,
                )

        self._run_transaction(action)
        self._audit(
            "add_tags_to_prompt",
            prompt_template_id,
            None,
            f"Added tags: {', '.join(cleaned_tags)}.",
        )

    def submit_prompt_for_review(self, prompt_template_id: int) -> None:
        def action(cursor: Any) -> None:
            cursor.execute(
                """
                SELECT ApprovalStatus
                FROM dbo.Prompt_Template
                WHERE PromptTemplateID = ?;
                """,
                prompt_template_id,
            )
            row = cursor.fetchone()
            if row is None:
                raise RecordNotFoundException("Prompt template was not found.")
            target_status = transition_prompt_status(str(row[0]), "InReview")
            cursor.execute(
                """
                UPDATE dbo.Prompt_Template
                SET ApprovalStatus = ?, SubmittedAt = SYSUTCDATETIME(),
                    UpdatedAt = SYSUTCDATETIME(), ReviewedByUserID = NULL,
                    ReviewedAt = NULL, ReviewNote = NULL
                WHERE PromptTemplateID = ?;
                """,
                target_status,
                prompt_template_id,
            )

        self._run_transaction(action)
        self._audit(
            "submit_prompt_for_review",
            prompt_template_id,
            None,
            "Submitted prompt template for review.",
        )

    def review_prompt(
        self, prompt_template_id: int, reviewer_user_id: int, approve: bool, note: str
    ) -> None:
        review_note = require_non_empty(note, "Review note")
        target_status = "Approved" if approve else "Rejected"

        def action(cursor: Any) -> None:
            self._require_reviewer(cursor, reviewer_user_id)
            cursor.execute(
                """
                SELECT ApprovalStatus
                FROM dbo.Prompt_Template
                WHERE PromptTemplateID = ?;
                """,
                prompt_template_id,
            )
            row = cursor.fetchone()
            if row is None:
                raise RecordNotFoundException("Prompt template was not found.")
            transition_prompt_status(str(row[0]), target_status)
            cursor.execute(
                """
                UPDATE dbo.Prompt_Template
                SET ApprovalStatus = ?, ReviewedByUserID = ?,
                    ReviewedAt = SYSUTCDATETIME(), ReviewNote = ?,
                    UpdatedAt = SYSUTCDATETIME()
                WHERE PromptTemplateID = ?;
                """,
                target_status,
                reviewer_user_id,
                review_note,
                prompt_template_id,
            )

        self._run_transaction(action)
        self._audit(
            "approve_prompt" if approve else "reject_prompt",
            prompt_template_id,
            reviewer_user_id,
            f"Prompt review completed: {target_status}.",
        )

    def retire_prompt(
        self, prompt_template_id: int, reviewer_user_id: int, note: str
    ) -> None:
        retirement_note = require_non_empty(note, "Retirement note")

        def action(cursor: Any) -> None:
            self._require_reviewer(cursor, reviewer_user_id)
            cursor.execute(
                """
                SELECT ApprovalStatus
                FROM dbo.Prompt_Template
                WHERE PromptTemplateID = ?;
                """,
                prompt_template_id,
            )
            row = cursor.fetchone()
            if row is None:
                raise RecordNotFoundException("Prompt template was not found.")
            transition_prompt_status(str(row[0]), "Retired")
            cursor.execute(
                """
                UPDATE dbo.Prompt_Template
                SET ApprovalStatus = N'Retired', ReviewedByUserID = ?,
                    ReviewedAt = SYSUTCDATETIME(), ReviewNote = ?,
                    UpdatedAt = SYSUTCDATETIME()
                WHERE PromptTemplateID = ?;
                """,
                reviewer_user_id,
                retirement_note,
                prompt_template_id,
            )

        self._run_transaction(action)
        self._audit(
            "retire_prompt",
            prompt_template_id,
            reviewer_user_id,
            "Retired an approved prompt template.",
        )

    def get_approved_prompts(self) -> list[dict[str, Any]]:
        return self._fetch_all(
            """
            SELECT PromptTemplateID, Title, PromptText, CreatedAt
            FROM dbo.Prompt_Template
            WHERE ApprovalStatus = N'Approved'
            ORDER BY Title;
            """
        )

    def record_usage(
        self,
        user_id: int,
        ai_model_id: int,
        prompt_template_id: int,
        tokens_used: int,
        summary: str | None = None,
    ) -> tuple[int, bool]:
        if isinstance(tokens_used, bool) or tokens_used <= 0:
            raise InvalidInputException("Tokens used must be a positive whole number.")
        if summary is not None:
            summary = summary.strip() or None

        def action(cursor: Any) -> tuple[int, bool]:
            cursor.execute(
                """
                DECLARE @NewUsageEventID bigint;
                DECLARE @BudgetWarning bit;
                EXEC dbo.usp_RecordUsage
                    @UserID = ?,
                    @AIModelID = ?,
                    @PromptTemplateID = ?,
                    @TokensUsed = ?,
                    @EventAt = NULL,
                    @Summary = ?,
                    @UsageEventID = @NewUsageEventID OUTPUT,
                    @BudgetWarning = @BudgetWarning OUTPUT;
                SELECT @NewUsageEventID, @BudgetWarning;
                """,
                user_id,
                ai_model_id,
                prompt_template_id,
                tokens_used,
                summary,
            )
            row = cursor.fetchone()
            return int(row[0]), bool(row[1])

        event_id, warning = self._run_transaction(action)
        self._audit(
            "record_usage",
            event_id,
            user_id,
            f"Recorded {tokens_used} tokens; event ID {event_id}.",
        )
        return event_id, warning

    def get_usage_history(self, department_id: int | None = None) -> list[dict[str, Any]]:
        query = """
            SELECT ue.UsageEventID, ue.EventAt, ue.TokensUsed, ue.Cost,
                   ue.IsFlagged, ue.Summary, u.UserID, u.FullName,
                   d.DepartmentName, m.ModelName, p.Title AS PromptTitle
            FROM dbo.Usage_Event AS ue
            INNER JOIN dbo.Users AS u ON u.UserID = ue.UserID
            INNER JOIN dbo.Department AS d ON d.DepartmentID = u.DepartmentID
            INNER JOIN dbo.AI_Model AS m ON m.AIModelID = ue.AIModelID
            INNER JOIN dbo.Prompt_Template AS p
                ON p.PromptTemplateID = ue.PromptTemplateID
        """
        if department_id is not None:
            query += " WHERE d.DepartmentID = ?"
            query += " ORDER BY ue.EventAt DESC;"
            return self._fetch_all(query, (department_id,))
        return self._fetch_all(query + " ORDER BY ue.EventAt DESC;")

    def detect_and_view_policy_violations(self) -> list[dict[str, Any]]:
        policy_terms = {
            "SensitiveData": ("ssn", "social security number", "personal data"),
            "CredentialDisclosure": ("password", "api key", "access token", "secret key"),
            "ConfidentialData": ("confidential", "restricted information"),
        }

        def action(cursor: Any) -> list[dict[str, Any]]:
            cursor.execute(
                """
                SELECT UsageEventID, Summary
                FROM dbo.Usage_Event
                WHERE IsFlagged = 0 AND Summary IS NOT NULL;
                """
            )
            candidates = cursor.fetchall()
            detected: list[dict[str, Any]] = []
            for candidate in candidates:
                event_id = int(candidate[0])
                summary = str(candidate[1]).casefold()
                matching_types = [
                    violation_type
                    for violation_type, terms in policy_terms.items()
                    if any(term in summary for term in terms)
                ]
                if not matching_types:
                    continue
                cursor.execute(
                    "UPDATE dbo.Usage_Event SET IsFlagged = 1 WHERE UsageEventID = ?;",
                    event_id,
                )
                for violation_type in matching_types:
                    cursor.execute(
                        """
                        INSERT INTO dbo.Violation
                            (UsageEventID, ViolationType, Description)
                        OUTPUT INSERTED.ViolationID
                        VALUES (?, ?, ?);
                        """,
                        event_id,
                        violation_type,
                        f"Usage summary matched a policy review term ({violation_type}).",
                    )
                    violation_id = int(cursor.fetchone()[0])
                    detected.append(
                        {
                            "ViolationID": violation_id,
                            "UsageEventID": event_id,
                            "ViolationType": violation_type,
                            "Status": "Open",
                        }
                    )
            return detected

        detected = self._run_transaction(action)
        for violation in detected:
            self._audit(
                "detect_policy_violation",
                violation["ViolationID"],
                "system",
                f"Detected {violation['ViolationType']} for usage "
                f"{violation['UsageEventID']}.",
            )
        return self._fetch_all(
            """
            SELECT v.ViolationID, v.UsageEventID, v.ViolationType,
                   v.Description, v.Status, v.DetectedAt,
                   v.ResolutionNote, u.FullName AS PerformedBy,
                   d.DepartmentName
            FROM dbo.Violation AS v
            INNER JOIN dbo.Usage_Event AS ue ON ue.UsageEventID = v.UsageEventID
            INNER JOIN dbo.Users AS u ON u.UserID = ue.UserID
            INNER JOIN dbo.Department AS d ON d.DepartmentID = u.DepartmentID
            ORDER BY v.DetectedAt DESC;
            """
        )

    def resolve_violation(
        self, violation_id: int, reviewer_user_id: int, resolution_note: str
    ) -> None:
        note = ensure_resolution_note(resolution_note)

        def action(cursor: Any) -> None:
            self._require_reviewer(cursor, reviewer_user_id)
            cursor.execute("SELECT Status FROM dbo.Violation WHERE ViolationID = ?;", violation_id)
            row = cursor.fetchone()
            if row is None:
                raise RecordNotFoundException("Violation was not found.")
            if row[0] != "Open":
                raise InvalidInputException("Only open violations can be resolved.")
            cursor.execute(
                """
                UPDATE dbo.Violation
                SET Status = N'Resolved', ResolvedByUserID = ?,
                    ResolvedAt = SYSUTCDATETIME(), ResolutionNote = ?
                WHERE ViolationID = ? AND Status = N'Open';
                """,
                reviewer_user_id,
                note,
                violation_id,
            )

        self._run_transaction(action)
        self._audit(
            "resolve_violation",
            violation_id,
            reviewer_user_id,
            "Resolved violation with reviewer note.",
        )

    def get_department_monthly_budget(
        self, department_id: int, month: date
    ) -> dict[str, Any]:
        month_start = date(month.year, month.month, 1)
        rows = self._fetch_all(
            """
            SELECT d.DepartmentID, d.DepartmentName, b.BudgetMonth,
                   b.BudgetAmount,
                   COALESCE(SUM(ue.Cost), CONVERT(decimal(19,6), 0)) AS AmountSpent
            FROM dbo.Department AS d
            LEFT JOIN dbo.Budget AS b
                ON b.DepartmentID = d.DepartmentID AND b.BudgetMonth = ?
            LEFT JOIN dbo.Users AS u ON u.DepartmentID = d.DepartmentID
            LEFT JOIN dbo.Usage_Event AS ue
                ON ue.UserID = u.UserID AND ue.EventAt >= ?
               AND ue.EventAt < DATEADD(month, 1, ?)
            WHERE d.DepartmentID = ?
            GROUP BY d.DepartmentID, d.DepartmentName, b.BudgetMonth, b.BudgetAmount;
            """,
            (month_start, month_start, month_start, department_id),
        )
        if not rows:
            raise RecordNotFoundException("Department was not found.")
        row = rows[0]
        budget_amount = row["BudgetAmount"]
        if budget_amount is None:
            raise RecordNotFoundException("No budget is configured for this month.")
        spent = Decimal(row["AmountSpent"])
        budget_amount = Decimal(budget_amount)
        return {
            **row,
            "BudgetAmount": budget_amount,
            "AmountSpent": spent,
            "UtilizationPercent": budget_utilization_percentage(spent, budget_amount),
            "BudgetWarning": is_budget_warning(spent, budget_amount),
        }

    def report_cost_per_department(self) -> list[dict[str, Any]]:
        return self._fetch_all(
            """
            SELECT DepartmentID, DepartmentName, BudgetMonth,
                   UsageEventCount, TokensUsed, TotalCost
            FROM dbo.vw_CostPerDepartmentPerMonth
            ORDER BY BudgetMonth DESC, DepartmentName;
            """
        )

    def report_most_used_prompts(self) -> list[dict[str, Any]]:
        return self._fetch_all(
            """
            SELECT PromptTemplateID, Title, ApprovalStatus,
                   UsageCount, TokensUsed, TotalCost, UsageRank
            FROM dbo.vw_MostUsedPromptTemplates
            ORDER BY UsageRank, Title;
            """
        )

    def report_violations_by_type(self) -> list[dict[str, Any]]:
        return self._fetch_all(
            """
            SELECT ViolationType, ViolationCount, OpenCount, ResolvedCount
            FROM dbo.vw_ViolationsByType
            ORDER BY ViolationCount DESC, ViolationType;
            """
        )

    @staticmethod
    def _validate_money(amount: Decimal, label: str, allow_zero: bool) -> None:
        if not isinstance(amount, Decimal) or not amount.is_finite():
            raise InvalidInputException(f"{label} must be a finite Decimal value.")
        if amount < 0 or (not allow_zero and amount == 0):
            qualifier = "non-negative" if allow_zero else "greater than zero"
            raise InvalidInputException(f"{label} must be {qualifier}.")

    def _insert(
        self,
        query: str,
        parameters: tuple[Any, ...],
        operation: str,
        performed_by: int | str | None,
        summary: str,
    ) -> int:
        def action(cursor: Any) -> int:
            cursor.execute(query, *parameters)
            row = cursor.fetchone()
            if row is None:
                raise DatabaseConnectionException(
                    f"{operation} completed without returning its new record ID."
                )
            return int(row[0])

        record_id = self._run_transaction(action)
        self._audit(operation, record_id, performed_by, summary)
        return record_id

    def _fetch_all(
        self, query: str, parameters: tuple[Any, ...] = ()
    ) -> list[dict[str, Any]]:
        import pyodbc

        try:
            with self.sql_connection.connect() as connection:
                cursor = connection.cursor()
                try:
                    cursor.execute(query, *parameters)
                    columns = [column[0] for column in cursor.description]
                    return [dict(zip(columns, row)) for row in cursor.fetchall()]
                finally:
                    cursor.close()
        except pyodbc.Error as exc:
            self._raise_database_error(exc)

    def _run_transaction(self, action: Callable[[Any], Any]) -> Any:
        import pyodbc

        try:
            with self.sql_connection.connect() as connection:
                cursor = connection.cursor()
                try:
                    result = action(cursor)
                    connection.commit()
                    return result
                except pyodbc.Error as exc:
                    connection.rollback()
                    self._raise_database_error(exc)
                finally:
                    cursor.close()
        except pyodbc.Error as exc:
            self._raise_database_error(exc)
        raise DatabaseConnectionException("SQL transaction ended without a result.")

    def _audit(
        self,
        operation: str,
        record_id: int | str,
        performed_by: int | str | None,
        summary: str,
    ) -> None:
        self.activity_log.log_write(operation, record_id, performed_by, summary)

    @staticmethod
    def _require_reviewer(cursor: Any, user_id: int) -> None:
        cursor.execute(
            "SELECT UserRole FROM dbo.Users WHERE UserID = ? AND IsActive = 1;",
            user_id,
        )
        row = cursor.fetchone()
        if row is None:
            raise RecordNotFoundException("Reviewer user was not found or is inactive.")
        if row[0] not in {"Reviewer", "Admin"}:
            raise InvalidInputException("Only a reviewer or admin can perform this action.")

    @staticmethod
    def _raise_database_error(error: Exception) -> NoReturn:
        message = str(error)
        normalized = message.casefold()
        if "prompt template" in normalized and (
            "not approved" in normalized or "not found" in normalized
        ):
            raise UnapprovedPromptException(message) from error
        if "ai model" in normalized and (
            "not approved" in normalized or "not found" in normalized
        ):
            raise UnapprovedModelException(message) from error
        if "budget" in normalized and (
            "exceed" in normalized or "configured" in normalized
        ):
            raise BudgetExceededException(message) from error
        if "duplicate" in normalized or "unique" in normalized:
            raise InvalidInputException(
                "A record with the same unique value already exists."
            ) from error
        if "foreign key" in normalized or "constraint" in normalized:
            raise RecordNotFoundException(
                "A related database record was not found or the value is invalid."
            ) from error
        raise DatabaseConnectionException(f"SQL Server operation failed: {message}") from error


# Console application
class ConsoleApplication:
    MENU = (
        "1. Register Department",
        "2. Register User",
        "3. Register AI Model",
        "4. Set Department Monthly Budget",
        "5. Create Prompt Template",
        "6. Add Tags to Prompt",
        "7. Submit Prompt for Review",
        "8. Approve or Reject Prompt",
        "9. View Approved Prompts",
        "10. Record AI Usage",
        "11. View Usage History",
        "12. Detect and View Policy Violations",
        "13. Resolve Violation",
        "14. View Department Monthly Budget",
        "15. Report R1 - Cost per Department",
        "16. Report R2 - Most Used Prompts",
        "17. Report R3 - Violations by Type",
        "18. View MongoDB Activity Logs",
        "19. View Activity Counts by Operation",
        "20. Exit",
    )

    def __init__(
        self,
        service: GovernanceService | None = None,
        activity_log: MongoActivityLog | None = None,
    ) -> None:
        self.service = service or GovernanceService()
        self.activity_log = activity_log or MongoActivityLog()

    def run(self) -> None:
        while True:
            print("\n=== GenAI Usage Governance and Prompt Library Hub ===")
            for item in self.MENU:
                print(item)
            try:
                choice = read_integer("Choose an option: ", "Menu option", minimum=1)
                if choice == 20:
                    print("Goodbye.")
                    return
                self._dispatch(choice)
            except GovernanceException as exc:
                print(f"Operation failed: {exc}")
            except (EOFError, KeyboardInterrupt):
                print("\nApplication stopped.")
                return

    def _dispatch(self, choice: int) -> None:
        actions = {
            1: self._register_department,
            2: self._register_user,
            3: self._register_model,
            4: self._set_budget,
            5: self._create_prompt,
            6: self._add_tags,
            7: self._submit_prompt,
            8: self._review_prompt,
            9: self._view_approved_prompts,
            10: self._record_usage,
            11: self._view_usage_history,
            12: self._view_violations,
            13: self._resolve_violation,
            14: self._view_budget,
            15: self._report_cost,
            16: self._report_prompts,
            17: self._report_violations,
            18: self._view_activity_logs,
            19: self._view_activity_counts,
        }
        action = actions.get(choice)
        if action is None:
            raise InvalidInputException("Choose a menu option from 1 to 20.")
        action()

    def _register_department(self) -> None:
        name = read_required("Department name: ", "Department name")
        description = input("Description (optional): ").strip() or None
        print(f"Department registered. ID: {self.service.register_department(name, description)}")

    def _register_user(self) -> None:
        department_id = read_integer("Department ID: ", "Department ID")
        name = read_required("Full name: ", "Full name")
        email = read_required("Email: ", "Email")
        role = input("Role [User/Reviewer/Admin] (default User): ").strip() or "User"
        record_id = self.service.register_user(department_id, name, email, role)
        print(f"User registered. ID: {record_id}")

    def _register_model(self) -> None:
        name = read_required("Model name: ", "Model name")
        provider = read_required("Provider: ", "Provider")
        price = read_decimal(
            "Price per 1,000 tokens: ", "Price per 1,000 tokens", Decimal("0")
        )
        record_id = self.service.register_ai_model(name, provider, price)
        print(f"AI model registered and approved. ID: {record_id}")

    def _set_budget(self) -> None:
        department_id = read_integer("Department ID: ", "Department ID")
        month = read_date("Budget month (YYYY-MM-DD): ", "Budget month")
        amount = read_decimal("Budget amount: ", "Budget amount", Decimal("0.000001"))
        user_id = read_integer("Created by user ID: ", "User ID")
        record_id = self.service.set_department_monthly_budget(
            department_id, month.replace(day=1), amount, user_id
        )
        print(f"Department budget saved. ID: {record_id}")

    def _create_prompt(self) -> None:
        title = read_required("Prompt title: ", "Prompt title")
        text = read_required("Prompt text (one line): ", "Prompt text")
        creator_id = read_integer("Created by user ID: ", "User ID")
        record_id = self.service.create_prompt_template(title, text, creator_id)
        print(f"Prompt template created as Draft. ID: {record_id}")

    def _add_tags(self) -> None:
        prompt_id = read_integer("Prompt template ID: ", "Prompt template ID")
        raw_tags = read_required("Comma-separated tags: ", "Tags")
        tags = [tag.strip() for tag in raw_tags.split(",") if tag.strip()]
        self.service.add_tags_to_prompt(prompt_id, tags)
        print("Tags added.")

    def _submit_prompt(self) -> None:
        prompt_id = read_integer("Prompt template ID: ", "Prompt template ID")
        self.service.submit_prompt_for_review(prompt_id)
        print("Prompt submitted for review.")

    def _review_prompt(self) -> None:
        prompt_id = read_integer("Prompt template ID: ", "Prompt template ID")
        reviewer_id = read_integer("Reviewer user ID: ", "Reviewer user ID")
        decision = read_required(
            "Decision (A=approve, R=reject, T=retire): ", "Decision"
        ).upper()
        if decision not in {"A", "R", "T"}:
            raise InvalidInputException("Decision must be A, R, or T.")
        note = read_required("Review note: ", "Review note")
        if decision == "T":
            self.service.retire_prompt(prompt_id, reviewer_id, note)
        else:
            self.service.review_prompt(prompt_id, reviewer_id, decision == "A", note)
        print("Prompt review saved.")

    def _view_approved_prompts(self) -> None:
        self._print_rows(self.service.get_approved_prompts())

    def _record_usage(self) -> None:
        user_id = read_integer("User ID: ", "User ID")
        model_id = read_integer("Approved AI model ID: ", "AI model ID")
        prompt_id = read_integer("Approved prompt template ID: ", "Prompt ID")
        tokens = read_integer("Tokens used: ", "Tokens used")
        summary = input("Short usage summary (optional): ").strip() or None
        event_id, warning = self.service.record_usage(
            user_id, model_id, prompt_id, tokens, summary
        )
        print(f"Usage recorded. Event ID: {event_id}")
        if warning:
            print("Warning: department budget usage has reached at least 80%.")

    def _view_usage_history(self) -> None:
        raw_department_id = input("Department ID (blank for all): ").strip()
        department_id = None
        if raw_department_id:
            try:
                department_id = int(raw_department_id)
            except ValueError as exc:
                raise InvalidInputException(
                    "Department ID must be a whole number."
                ) from exc
            if department_id <= 0:
                raise InvalidInputException("Department ID must be positive.")
        self._print_rows(self.service.get_usage_history(department_id))

    def _view_violations(self) -> None:
        self._print_rows(self.service.detect_and_view_policy_violations())

    def _resolve_violation(self) -> None:
        violation_id = read_integer("Violation ID: ", "Violation ID")
        reviewer_id = read_integer("Reviewer user ID: ", "Reviewer user ID")
        note = read_required("Resolution note: ", "Resolution note")
        self.service.resolve_violation(violation_id, reviewer_id, note)
        print("Violation resolved.")

    def _view_budget(self) -> None:
        department_id = read_integer("Department ID: ", "Department ID")
        month = read_date("Month (YYYY-MM-DD): ", "Month")
        self._print_rows(
            [self.service.get_department_monthly_budget(department_id, month)]
        )

    def _report_cost(self) -> None:
        self._print_rows(self.service.report_cost_per_department())

    def _report_prompts(self) -> None:
        self._print_rows(self.service.report_most_used_prompts())

    def _report_violations(self) -> None:
        self._print_rows(self.service.report_violations_by_type())

    def _view_activity_logs(self) -> None:
        record_id = read_required("Related record ID: ", "Related record ID")
        start_raw = input("Start date YYYY-MM-DD (blank for any): ").strip()
        end_raw = input("End date YYYY-MM-DD (blank for any): ").strip()
        start = self._date_boundary(start_raw) if start_raw else None
        end = self._date_boundary(end_raw) if end_raw else None
        self._print_rows(
            self.activity_log.find_by_record_and_date_range(record_id, start, end)
        )

    def _view_activity_counts(self) -> None:
        self._print_rows(self.activity_log.count_by_operation())

    @staticmethod
    def _date_boundary(value: str) -> datetime:
        try:
            parsed_date = datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError as exc:
            raise InvalidInputException("Dates must use YYYY-MM-DD format.") from exc
        return datetime.combine(parsed_date, time.min, tzinfo=timezone.utc)

    @staticmethod
    def _print_rows(rows: list[dict[str, Any]]) -> None:
        if not rows:
            print("No records found.")
            return
        for index, row in enumerate(rows, start=1):
            print(f"\nRecord {index}")
            for key, value in row.items():
                print(f"  {key}: {value}")


def main() -> None:
    try:
        ConsoleApplication().run()
    except GovernanceException as exc:
        print(f"Application could not start: {exc}")


if __name__ == "__main__":
    main()
