"""
Test di integrazione per il database usando testcontainers.

Coprono:
- connettività (ping / SELECT 1)
- creazione delle tabelle (nmap_jobs)
- colonne presenti sul modello NmapJob
- operazioni CRUD tramite BaseRepository
"""

import pytest
from sqlalchemy import Inspector, inspect, text

from nmap_service.core.enums import TaskStatus
from nmap_service.database.crud import BaseRepository
from nmap_service.scan_manager.models import NmapJob


class TestDatabaseConnectivity:
    """Verifica che il database sia raggiungibile e risponda correttamente."""

    def test_ping_select_1(self, db_engine):
        """Il database deve rispondere a SELECT 1 con il valore 1."""
        with db_engine.connect() as conn:
            result = conn.execute(text("SELECT 1"))
            assert result.scalar() == 1

    def test_postgres_version_returned(self, db_engine):
        """SELECT version() deve restituire una stringa che contiene 'PostgreSQL'."""
        with db_engine.connect() as conn:
            version: str = conn.execute(text("SELECT version()")).scalar()
        assert version is not None
        assert "PostgreSQL" in version

    def test_pool_pre_ping(self, db_engine):
        """
        pool_pre_ping=True è attivo: acquisire e rilasciare una connessione
        dal pool non deve sollevare eccezioni.
        """
        conn = db_engine.connect()
        conn.close()  # restituita al pool senza errori


class TestTableCreation:
    """Verifica che init_db (create_all) abbia creato le tabelle attese."""

    @pytest.fixture(scope="class")
    def inspector(self, db_engine) -> Inspector:
        return inspect(db_engine)

    def test_nmap_jobs_table_exists(self, inspector):
        """La tabella 'nmap_jobs' deve esistere nello schema public."""
        tables = inspector.get_table_names(schema="public")
        assert "nmap_jobs" in tables

    def test_nmap_jobs_has_primary_key(self, inspector):
        """La tabella 'nmap_jobs' deve avere una PK su 'id'."""
        pk = inspector.get_pk_constraint("nmap_jobs", schema="public")
        assert "id" in pk["constrained_columns"]

    def test_nmap_jobs_columns_present(self, inspector):
        """Tutte le colonne definite nel modello devono essere presenti."""
        columns = {
            col["name"] for col in inspector.get_columns("nmap_jobs", schema="public")
        }
        expected = {
            "id",
            "target",
            "ports",
            "arguments",
            "status",
            "created_at",
            "started_at",
            "completed_at",
            "result",
            "error_message",
            "exit_code",
        }
        assert expected.issubset(columns), f"Colonne mancanti: {expected - columns}"

    def test_nmap_jobs_indexed_columns(self, inspector):
        """Le colonne 'target' e 'status' devono avere un indice."""
        indexes = inspector.get_indexes("nmap_jobs", schema="public")
        indexed_cols: set[str] = set()
        for idx in indexes:
            indexed_cols.update(idx["column_names"])
        assert "target" in indexed_cols
        assert "status" in indexed_cols


class TestNmapJobRepository:
    """Test CRUD su NmapJob tramite BaseRepository, con rollback per isolamento."""

    def test_create_job_returns_with_id(self, db_session):
        repo = BaseRepository(NmapJob, db_session)
        job = repo.create(NmapJob(target="192.168.1.1", ports="22,80,443"))

        assert job.id is not None
        assert job.target == "192.168.1.1"
        assert job.ports == "22,80,443"
        assert job.status == TaskStatus.PENDING

    def test_create_job_default_status_is_pending(self, db_session):
        repo = BaseRepository(NmapJob, db_session)
        job = repo.create(NmapJob(target="10.0.0.1"))

        assert job.status == TaskStatus.PENDING

    def test_get_existing_job(self, db_session):
        repo = BaseRepository(NmapJob, db_session)
        created = repo.create(NmapJob(target="10.0.0.2"))

        fetched = repo.get(created.id)
        assert fetched is not None
        assert fetched.id == created.id
        assert fetched.target == "10.0.0.2"

    def test_get_nonexistent_job_returns_none(self, db_session):
        repo = BaseRepository(NmapJob, db_session)
        assert repo.get(999_999) is None

    def test_get_all_returns_created_jobs(self, db_session):
        repo = BaseRepository(NmapJob, db_session)
        before = len(repo.get_all())

        repo.create(NmapJob(target="172.16.0.1"))
        repo.create(NmapJob(target="172.16.0.2"))

        after = repo.get_all()
        assert len(after) == before + 2

    def test_get_all_respects_limit(self, db_session):
        repo = BaseRepository(NmapJob, db_session)
        for i in range(5):
            repo.create(NmapJob(target=f"10.1.1.{i}"))

        result = repo.get_all(limit=3)
        assert len(result) <= 3

    def test_delete_existing_job(self, db_session):
        repo = BaseRepository(NmapJob, db_session)
        created = repo.create(NmapJob(target="192.168.0.99"))

        deleted = repo.delete(created.id)
        assert deleted is True
        assert repo.get(created.id) is None

    def test_delete_nonexistent_job_returns_false(self, db_session):
        repo = BaseRepository(NmapJob, db_session)
        assert repo.delete(999_999) is False

    def test_job_with_arguments(self, db_session):
        repo = BaseRepository(NmapJob, db_session)
        job = repo.create(
            NmapJob(target="10.0.0.3", ports="1-1024", arguments="-sV -O")
        )

        fetched = repo.get(job.id)
        assert fetched.arguments == "-sV -O"
        assert fetched.ports == "1-1024"
