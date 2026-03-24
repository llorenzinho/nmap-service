import pytest
from sqlmodel import Session, SQLModel, create_engine
from testcontainers.postgres import PostgresContainer

# Import del modello per registrare la metadata SQLModel
from nmap_service.scan_manager.models import NmapJob  # noqa: F401

POSTGRES_IMAGE = "postgres:18-alpine"


@pytest.fixture(scope="session")
def postgres_container():
    """Avvia un container PostgreSQL per l'intera sessione di test."""
    with PostgresContainer(POSTGRES_IMAGE) as container:
        yield container


@pytest.fixture(scope="session")
def db_engine(postgres_container):
    """
    Crea un SQLAlchemy engine collegato al container.

    Nota: il progetto usa psycopg (v3) con psycopg[binary], ma DatabaseCfg
    genera URL con il dialetto psycopg2. Qui usiamo direttamente il dialetto
    corretto `postgresql+psycopg` per compatibilità con la dipendenza installata.
    """
    url = postgres_container.get_connection_url()
    # testcontainers restituisce postgresql+psycopg2://... ma il progetto usa
    # psycopg v3 (psycopg[binary]), quindi sostituiamo il dialetto.
    url = url.replace("postgresql+psycopg2://", "postgresql+psycopg://")

    engine = create_engine(url, pool_pre_ping=True, echo=False)
    SQLModel.metadata.create_all(engine)
    yield engine
    SQLModel.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture()
def db_session(db_engine):
    """Sessione isolata per ogni test: esegue rollback alla fine."""
    with db_engine.connect() as conn:
        transaction = conn.begin()
        with Session(bind=conn) as session:
            yield session
            session.flush()
        transaction.rollback()
