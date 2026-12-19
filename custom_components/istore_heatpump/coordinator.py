from datetime import timedelta
import logging
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

_LOGGER = logging.getLogger(__name__)

class iStoreCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, api):
        self.api = api

        super().__init__(
            hass,
            _LOGGER,
            name="iStore Heat Pump",
            update_interval=timedelta(seconds=30),
        )

    async def _async_update_data(self):
        """Fetch latest data from iStore API."""
        try:
            data = await self.api.get_measurements()
        except Exception as e:
            raise UpdateFailed(f"iStore update failed: {e}") from e
        if not isinstance(data, dict) or not isinstance(data.get("data"), dict):
            raise UpdateFailed("iStore measurement response is missing valid data")
        return data["data"]  # the dict keyed by mdm_id
