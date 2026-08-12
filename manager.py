"""
NYC Subway Plugin for LEDMatrix

Displays real-time NYC subway arrival information using the
MTA GTFS-Realtime feed.

API Version: 1.0.0
"""

import csv
import time
from pathlib import Path
from typing import Any, Dict

import requests
from PIL import Image, ImageDraw
from google.transit import gtfs_realtime_pb2

from src.plugin_system.base_plugin import BasePlugin


# ---------------------------------------------------------------------------
# MTA DATA
# ---------------------------------------------------------------------------

# B/D/F/M GTFS-Realtime feed
MTA_F_FEED = (
    "https://api-endpoint.mta.info/"
    "Dataservice/mtagtfsfeeds/nyct%2Fgtfs-bdfm"
)

# Directory containing this plugin
PLUGIN_DIR = Path(__file__).resolve().parent

# Static GTFS trips file stored inside the plugin
GTFS_TRIPS_PATH = PLUGIN_DIR / "assets" / "trips.txt"


def load_static_trips(path: Path) -> Dict[str, str]:
    """
    Load static MTA trip IDs and their corresponding headsigns.

    The realtime MTA feed may use a shortened version of the static trip ID,
    so both the full ID and shortened ID are stored.

    Example static ID:
        AFA26GEN-1037-Sunday-00_132700_F..N20R

    Shortened ID:
        132700_F..N20R
    """

    trips: Dict[str, str] = {}

    if not path.exists():
        raise FileNotFoundError(
            f"Static GTFS trips file does not exist: {path}"
        )

    with path.open(
        mode="r",
        newline="",
        encoding="utf-8-sig",
    ) as file:
        reader = csv.DictReader(file)

        for row in reader:
            trip_id = (row.get("trip_id") or "").strip()
            headsign = (row.get("trip_headsign") or "").strip()

            if not trip_id:
                continue

            # Store the complete static trip ID.
            trips[trip_id] = headsign

            # Also store the shortened ID used by the realtime feed.
            parts = trip_id.split("_")

            if len(parts) >= 2:
                short_id = "_".join(parts[-2:])
                trips[short_id] = headsign

    return trips


class SubwayPlugin(BasePlugin):
    """
    NYC Subway display plugin.

    Configuration options:

        enabled:
            Enable or disable the plugin.

        station_name:
            Station name shown in the upper-right corner.

        uptown_id:
            GTFS stop ID for the uptown platform.

        downtown_id:
            GTFS stop ID for the downtown platform.

        default_name:
            Destination displayed when a realtime trip cannot be matched
            to the static GTFS trips file.

        update_interval:
            Minimum number of seconds between MTA feed requests.

        view_duration:
            Number of seconds before switching between Uptown
            and Downtown views.
    """

    def __init__(
        self,
        plugin_id: str,
        config: Dict[str, Any],
        display_manager,
        cache_manager,
        plugin_manager,
    ):
        """
        Initialize the NYC Subway plugin.
        """

        super().__init__(
            plugin_id,
            config,
            display_manager,
            cache_manager,
            plugin_manager,
        )

        # ---------------------------------------------------------------
        # CONFIGURATION
        # ---------------------------------------------------------------

        self.subway_station = str(
            config.get("station_name", "2 Av")
        )

        self.uptown_id = str(
            config.get("uptown_id", "F14N")
        )

        self.downtown_id = str(
            config.get("downtown_id", "F14S")
        )

        self.default_name = str(
            config.get("default_name", "")
        )

        self.update_interval = float(
            config.get("update_interval", 10)
        )

        self.view_duration = float(
            config.get("view_duration", 5)
        )

        # ---------------------------------------------------------------
        # STATIC GTFS DATA
        # ---------------------------------------------------------------

        try:
            self.static_trips = load_static_trips(
                GTFS_TRIPS_PATH
            )

            self.logger.info(
                "Loaded %d static subway trip mappings",
                len(self.static_trips),
            )

        except Exception as exc:
            self.logger.error(
                "Unable to load static GTFS trips file %s: %s",
                GTFS_TRIPS_PATH,
                exc,
            )

            self.static_trips = {}

        # ---------------------------------------------------------------
        # REALTIME DATA
        # ---------------------------------------------------------------

        self.data = {
            "uptown": [],
            "downtown": [],
        }

        self.last_fetch = 0.0

        # ---------------------------------------------------------------
        # DISPLAY STATE
        # ---------------------------------------------------------------

        self.view = "uptown"

        self.last_view_switch = time.time()

        # Destination scrolling
        self.scroll_offset = 0
        self.scroll_speed = 1

        self.scroll_pause = 20
        self._scroll_pause_counter = 0

        self.logger.info(
            "NYC Subway plugin initialized: "
            "station=%s, uptown=%s, downtown=%s",
            self.subway_station,
            self.uptown_id,
            self.downtown_id,
        )

    # ------------------------------------------------------------------
    # DATA
    # ------------------------------------------------------------------

    def _get_trip_headsign(
        self,
        realtime_id: str,
    ) -> str:
        """
        Find the destination/headsign for a realtime MTA trip ID.
        """

        if not realtime_id:
            return self.default_name

        # First try an exact match.
        destination = self.static_trips.get(
            realtime_id
        )

        if destination:
            return destination

        # Sometimes realtime IDs contain extra prefixes.
        # Try the shortened last-two-parts form.
        parts = realtime_id.split("_")

        if len(parts) >= 2:
            short_id = "_".join(parts[-2:])

            destination = self.static_trips.get(
                short_id
            )

            if destination:
                return destination

        return self.default_name

    def update(self) -> None:
        """
        Fetch current MTA GTFS-Realtime subway arrival data.
        """

        now = time.time()

        # The plugin system also controls update timing, but keeping this
        # local guard protects the MTA endpoint from accidental rapid calls.
        if now - self.last_fetch < self.update_interval:
            return

        self.last_fetch = now

        try:
            response = requests.get(
                MTA_F_FEED,
                timeout=10,
            )

            response.raise_for_status()

            feed = (
                gtfs_realtime_pb2.FeedMessage()
            )

            feed.ParseFromString(
                response.content
            )

            uptown = []
            downtown = []

            # Feed timestamp is normally provided by MTA.
            # Fall back to local current time if it is absent.
            feed_timestamp = getattr(
                feed.header,
                "timestamp",
                0,
            )

            current_time = (
                float(feed_timestamp)
                if feed_timestamp
                else time.time()
            )

            # ----------------------------------------------------------
            # PROCESS TRIPS
            # ----------------------------------------------------------

            for entity in feed.entity:

                if not entity.HasField(
                    "trip_update"
                ):
                    continue

                trip_update = (
                    entity.trip_update
                )

                trip = trip_update.trip

                realtime_id = (
                    trip.trip_id or ""
                )

                route_id = (
                    trip.route_id or "F"
                )

                destination = (
                    self._get_trip_headsign(
                        realtime_id
                    )
                )

                # ------------------------------------------------------
                # PROCESS STOPS FOR THIS TRIP
                # ------------------------------------------------------

                for stop_update in (
                    trip_update.stop_time_update
                ):

                    if not stop_update.HasField(
                        "arrival"
                    ):
                        continue

                    arrival_time = (
                        stop_update.arrival.time
                    )

                    if not arrival_time:
                        continue

                    delta_seconds = (
                        arrival_time
                        - current_time
                    )

                    delta_minutes = (
                        delta_seconds / 60.0
                    )

                    minutes = int(
                        delta_minutes
                    )

                    # Ignore trains that already left or
                    # are more than 30 minutes away.
                    if (
                        minutes < 0
                        or minutes > 30
                    ):
                        continue

                    stop_id = (
                        stop_update.stop_id
                    )

                    train = (
                        minutes,
                        destination,
                        route_id,
                    )

                    if (
                        stop_id
                        == self.uptown_id
                    ):
                        uptown.append(train)

                    elif (
                        stop_id
                        == self.downtown_id
                    ):
                        downtown.append(train)

            # ----------------------------------------------------------
            # SORT ARRIVALS
            # ----------------------------------------------------------

            self.data["uptown"] = (
                sorted(
                    uptown,
                    key=lambda train: train[0],
                )[:2]
            )

            self.data["downtown"] = (
                sorted(
                    downtown,
                    key=lambda train: train[0],
                )[:2]
            )

            self.logger.debug(
                "Subway update complete: "
                "%d uptown trains, "
                "%d downtown trains",
                len(self.data["uptown"]),
                len(self.data["downtown"]),
            )

        except requests.RequestException as exc:
            self.logger.error(
                "MTA GTFS request failed: %s",
                exc,
            )

        except Exception as exc:
            self.logger.exception(
                "Error processing subway data: %s",
                exc,
            )

    # ------------------------------------------------------------------
    # DRAW SUBWAY BULLET
    # ------------------------------------------------------------------

    def _draw_logo(
        self,
        line: str,
        x: int,
        y: int,
        size: int = 12,
    ) -> None:
        """
        Draw an NYC subway route bullet.
        """

        orange = (255, 99, 25)
        blue = (0, 57, 166)
        green = (0, 147, 60)
        red = (238, 53, 46)
        purple = (185, 51, 173)
        gray = (128, 129, 131)
        brown = (153, 102, 51)
        yellow = (252, 204, 10)
        white = (255, 255, 255)
        black = (0, 0, 0)

        line = (
            str(line).strip().upper()
        )

        if line in (
            "B",
            "D",
            "F",
            "M",
        ):
            fill = orange
            text_color = white

        elif line in (
            "A",
            "C",
            "E",
        ):
            fill = blue
            text_color = white

        elif line in (
            "4",
            "5",
            "6",
        ):
            fill = green
            text_color = white

        elif line in (
            "1",
            "2",
            "3",
        ):
            fill = red
            text_color = white

        elif line == "7":
            fill = purple
            text_color = white

        elif line in (
            "L",
            "S",
        ):
            fill = gray
            text_color = white

        elif line in (
            "J",
            "Z",
        ):
            fill = brown
            text_color = white

        elif line in (
            "N",
            "Q",
            "R",
            "W",
        ):
            fill = yellow
            text_color = black

        else:
            fill = orange
            text_color = white

        draw = ImageDraw.Draw(
            self.display_manager.image
        )

        draw.ellipse(
            (
                x,
                y,
                x + size - 1,
                y + size - 1,
            ),
            fill=fill,
        )

        # Hand-tuned placement for the tiny LED display.
        self.display_manager.draw_text(
            line,
            x=x + 2,
            y=y + 2,
            color=text_color,
            small_font=True,
        )

    # ------------------------------------------------------------------
    # DISPLAY
    # ------------------------------------------------------------------

    def display(
        self,
        force_clear: bool = False,
    ) -> None:
        """
        Draw subway arrival information on the LED matrix.
        """

        now = time.time()

        # --------------------------------------------------------------
        # SWITCH UPTOWN / DOWNTOWN VIEW
        # --------------------------------------------------------------

        if (
            now - self.last_view_switch
            >= self.view_duration
        ):
            if self.view == "uptown":
                self.view = "downtown"
            else:
                self.view = "uptown"

            self.last_view_switch = now

            self.scroll_offset = 0

            self._scroll_pause_counter = 0

            force_clear = True

        # --------------------------------------------------------------
        # CLEAR DISPLAY
        # --------------------------------------------------------------

        if force_clear:
            self.display_manager.clear()

        matrix = (
            self.display_manager.matrix
        )

        width = matrix.width

        # --------------------------------------------------------------
        # DETERMINE CURRENT DIRECTION
        # --------------------------------------------------------------

        is_uptown = (
            self.view == "uptown"
        )

        if is_uptown:
            header = "↑ Uptown"
            trains = self.data["uptown"]

        else:
            header = "↓ Downtown"
            trains = self.data["downtown"]

        # --------------------------------------------------------------
        # HEADER
        # --------------------------------------------------------------

        header_color = (
            230,
            225,
            211,
        )

        self.display_manager.draw_text(
            header,
            x=2,
            y=0,
            color=header_color,
            small_font=True,
        )

        # --------------------------------------------------------------
        # STATION NAME
        # --------------------------------------------------------------

        station_width = (
            self.display_manager.small_font.getlength(
                self.subway_station
            )
        )

        station_x = int(
            width - station_width
        )

        self.display_manager.draw_text(
            self.subway_station,
            x=station_x,
            y=0,
            color=header_color,
            small_font=True,
        )

        # --------------------------------------------------------------
        # TRAIN ROWS
        # --------------------------------------------------------------

        logo_x = 0

        destination_x = 13

        y = 11

        row_spacing = 12

        if not trains:
            self.display_manager.draw_text(
                "No trains",
                x=2,
                y=14,
                color=(150, 150, 150),
                small_font=True,
            )

        for (
            minutes,
            destination,
            line,
        ) in trains:

            # ----------------------------------------------------------
            # ARRIVAL TIME COLOR
            # ----------------------------------------------------------

            if minutes <= 2:
                time_color = (
                    255,
                    0,
                    0,
                )

            elif minutes <= 5:
                time_color = (
                    255,
                    200,
                    0,
                )

            else:
                time_color = (
                    0,
                    255,
                    0,
                )

            # ----------------------------------------------------------
            # SUBWAY BULLET
            # ----------------------------------------------------------

            self._draw_logo(
                line=line,
                x=logo_x,
                y=y - 2,
                size=11,
            )

            # ----------------------------------------------------------
            # ARRIVAL TIME
            # ----------------------------------------------------------

            time_text = (
                f"{minutes} min"
            )

            time_text_width = int(
                self.display_manager.small_font.getlength(
                    time_text
                )
            )

            time_x = int(
                width - time_text_width
            )

            # ----------------------------------------------------------
            # DESTINATION SPACE
            # ----------------------------------------------------------

            available_width = int(
                time_x
                - destination_x
                - 1
            )

            if available_width > 0:

                destination = (
                    destination
                    or self.default_name
                    or "Unknown"
                )

                destination_width = int(
                    self.display_manager.small_font.getlength(
                        destination
                    )
                )

                # ------------------------------------------------------
                # DESTINATION FITS
                # ------------------------------------------------------

                if (
                    destination_width
                    <= available_width
                ):
                    self.display_manager.draw_text(
                        destination,
                        x=destination_x,
                        y=y,
                        color=(
                            255,
                            255,
                            255,
                        ),
                        small_font=True,
                    )

                # ------------------------------------------------------
                # SCROLL LONG DESTINATION
                # ------------------------------------------------------

                else:
                    clip_height = 8

                    clip = Image.new(
                        "RGB",
                        (
                            available_width,
                            clip_height,
                        ),
                        (
                            0,
                            0,
                            0,
                        ),
                    )

                    clip_draw = (
                        ImageDraw.Draw(clip)
                    )

                    clip_draw.text(
                        (
                            -self.scroll_offset,
                            0,
                        ),
                        destination,
                        font=(
                            self.display_manager.small_font
                        ),
                        fill=(
                            255,
                            255,
                            255,
                        ),
                    )

                    self.display_manager.image.paste(
                        clip,
                        (
                            destination_x,
                            y,
                        ),
                    )

                    self.scroll_offset += (
                        self.scroll_speed
                    )

                    if (
                        self.scroll_offset
                        > destination_width
                    ):
                        self._scroll_pause_counter += 1

                        if (
                            self._scroll_pause_counter
                            > self.scroll_pause
                        ):
                            self.scroll_offset = 0

                            self._scroll_pause_counter = 0

            # ----------------------------------------------------------
            # DRAW MINUTES AT RIGHT EDGE
            # ----------------------------------------------------------

            self.display_manager.draw_text(
                time_text,
                x=time_x,
                y=y,
                color=time_color,
                small_font=True,
            )

            y += row_spacing

        # --------------------------------------------------------------
        # SEND FRAME TO MATRIX
        # --------------------------------------------------------------

        self.display_manager.update_display()