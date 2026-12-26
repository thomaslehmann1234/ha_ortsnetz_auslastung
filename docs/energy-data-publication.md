# Publish energy data

In the integration settings, select your battery state-of-charge and grid power sensors. You can also enter the usable battery capacity in kWh.

Enable **Publish battery and grid power at the measurement point** (**Batterie und Netzleistung am Messpunkt veröffentlichen**). This switch is off by default. The public map adds a battery icon when shared battery data is available. The popup shows the shared capacity and 24-hour charts for state of charge and grid power. Positive power means import and negative power means export.

Turning the switch off withdraws permission with the next valid measurement. The values and charts disappear from the public point when it reloads. Turning the switch back on shares new measurements received with permission. The configured metrics continue to contribute to cross-site statistics.

The target server must [support the publication flag](../API.md#optionale-veröffentlichung-von-batterie--und-netzdaten).
