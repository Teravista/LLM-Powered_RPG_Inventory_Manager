import importlib
import threading
from pathlib import Path


GOOGLE_CLOUD_SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]


# Cache and refresh credentials for the Vertex adapter across a run's cases.
class VertexAccessTokenProvider:
    # Prepare lazy credential and refresh transport setup.
    #
    # @param credentials_factory Override used by local credential tests.
    # @param request_factory Override used to create a refresh transport.
    # @param credentialsPath Optional credential file configured for this run.
    def __init__(
        self,
        credentials_factory=None,
        request_factory=None,
        *,
        credentialsPath: Path | None = None,
    ):
        self.credentialsFactory_ = credentials_factory
        self.requestFactory_ = request_factory
        self.credentialsPath_ = credentialsPath
        self.credentials_ = None
        self.request_ = None
        self.lock_ = threading.Lock()
    # __init__

    # Get a valid access token, refreshing it once when parallel attempts overlap.
    #
    # @return str - Valid access token for the selected Vertex connection.
    def __call__(self) -> str:
        with self.lock_:
            if self.credentials_ is None:
                self._LoadCredentials()

            if not self.credentials_.valid:
                self.credentials_.refresh(self.request_)
            if not self.credentials_.valid or not self.credentials_.token:
                raise RuntimeError("Unable to refresh Google Cloud Application Default Credentials")
            return self.credentials_.token
    # __call__

    # Resolve configured credentials and the transport used for future refreshes.
    def _LoadCredentials(self) -> None:
        if self.credentialsFactory_ is not None:
            self.credentials_, _ = self.credentialsFactory_(scopes=GOOGLE_CLOUD_SCOPES)
        else:
            auth = importlib.import_module("google.auth")
            if self.credentialsPath_ is None:
                self.credentials_, _ = auth.default(scopes=GOOGLE_CLOUD_SCOPES)
            else:
                self.credentials_, _ = auth.load_credentials_from_file(
                    str(self.credentialsPath_), scopes=GOOGLE_CLOUD_SCOPES,
                )

        if self.requestFactory_ is None:
            self.request_ = importlib.import_module("google.auth.transport.requests").Request()
        else:
            self.request_ = self.requestFactory_()
    # _LoadCredentials
