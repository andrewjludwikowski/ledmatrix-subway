"""
NYC Subway Plugin for LEDMatrix

Displays real-time NYC subway arrivals using the nyct-gtfs package.
"""

import time
from datetime import datetime
from typing import Any, Dict

from PIL import Image, ImageDraw
from nyct_gtfs import NYCTFeed

from src.plugin_system.base_plugin import BasePlugin


class SubwayPlugin(BasePlugin):

    def __init__(
        self,
        plugin_id: str,
        config: Dict[str, Any],
        display_manager,
        cache_manager,
        plugin_manager,
    ):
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

        # Which subway line/feed to load.
        # F automatically uses the B/D/F/M realtime feed.
        self.feed_line = str(
            config.get("feed_line", "F")
        )

        # ---------------------------------------------------------------
        # DATA
        # ---------------------------------------------------------------

        self.feed = None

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

        self.scroll_offset = 0
        self.scroll_speed = 1

        self.scroll_pause = 20
        self._scroll_pause_counter = 0

        self.logger.info(
            "NYC Subway plugin initialized: "
            "station=%s, uptown=%s, downtown=%s, feed=%s",
            self.subway_station,
            self.uptown_id,
            self.downtown_id,
            self.feed_line,
        )

    # ------------------------------------------------------------------
    # DATA
    # ------------------------------------------------------------------

    def update(self) -> None:
        """
        Fetch the current NYC subway realtime feed and determine the
        next trains arriving at the configured uptown/downntown platforms.
        """

        now = time.time()

        if now - self.last_fetch < self.update_interval:
            return

        self.last_fetch = now

        try:

            # First request creates the feed.
            # Future requests simply refresh it.
            if self.feed is None:
                self.feed = NYCTFeed(
                    self.feed_line
                )
            else:
                self.feed.refresh()

            uptown = []
            downtown = []

            current_time = datetime.now()

            # ----------------------------------------------------------
            # PROCESS TRAINS
            # ----------------------------------------------------------

            for train in self.feed.trips:

                route_id = (
                    train.route_id or self.feed_line
                )

                destination = (
                    train.headsign_text
                    or self.default_name
                    or "Unknown"
                )

                # nyct-gtfs already resolves:
                #
                # train.headsign_text
                #
                # so we no longer need trips.txt or trip-ID matching.

                for stop in train.stop_time_updates:

                    stop_id = stop.stop_id

                    if stop_id not in (
                        self.uptown_id,
                        self.downtown_id,
                    ):
                        continue

                    arrival = stop.arrival

                    if arrival is None:
                        continue

                    # Handle either timezone-aware or naive datetimes.
                    if (
                        getattr(arrival, "tzinfo", None)
                        is not None
                    ):
                        current = datetime.now(
                            arrival.tzinfo
                        )
                    else:
                        current = current_time

                    delta_seconds = (
                        arrival - current
                    ).total_seconds()

                    minutes = int(
                        delta_seconds / 60
                    )

                    # Ignore trains that have already passed
                    # or are too far away.
                    if minutes < 0 or minutes > 30:
                        continue

                    train_data = (
                        minutes,
                        destination,
                        route_id,
                    )

                    if stop_id == self.uptown_id:
                        uptown.append(
                            train_data
                        )

                    elif stop_id == self.downtown_id:
                        downtown.append(
                            train_data
                        )

            # ----------------------------------------------------------
            # SORT AND DEDUPLICATE
            # ----------------------------------------------------------

            self.data["uptown"] = self._clean_arrivals(
                uptown
            )

            self.data["downtown"] = self._clean_arrivals(
                downtown
            )

            self.logger.debug(
                "Subway update complete: "
                "%d uptown trains, "
                "%d downtown trains",
                len(self.data["uptown"]),
                len(self.data["downtown"]),
            )

        except Exception as exc:
            self.logger.exception(
                "Error updating NYC Subway data: %s",
                exc,
            )

    def _clean_arrivals(
        self,
        arrivals,
    ):
        """
        Sort arrival records and remove obvious duplicates.
        """

        arrivals = sorted(
            arrivals,
            key=lambda train: train[0],
        )

        cleaned = []
        seen = set()

        for train in arrivals:

            minutes, destination, route_id = train

            key = (
                minutes,
                destination,
                route_id,
            )

            if key in seen:
                continue

            seen.add(key)
            cleaned.append(train)

            if len(cleaned) >= 2:
                break

        return cleaned

    # ------------------------------------------------------------------
    # SUBWAY BULLET
    # ------------------------------------------------------------------

    def _draw_logo(
        self,
        line: str,
        x: int,
        y: int,
        size: int = 12,
    ) -> None:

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

        line = str(
            line
        ).strip().upper()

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

        now = time.time()

        # --------------------------------------------------------------
        # SWITCH DIRECTION
        # --------------------------------------------------------------

        if (
            now - self.last_view_switch
            >= self.view_duration
        ):

            self.view = (
                "downtown"
                if self.view == "uptown"
                else "uptown"
            )

            self.last_view_switch = now

            self.scroll_offset = 0
            self._scroll_pause_counter = 0

            force_clear = True

        # --------------------------------------------------------------
        # CLEAR
        # --------------------------------------------------------------

        if force_clear:
            self.display_manager.clear()

        matrix = self.display_manager.matrix

        width = matrix.width

        # --------------------------------------------------------------
        # CURRENT DIRECTION
        # --------------------------------------------------------------

        if self.view == "uptown":

            header = "↑ Uptown"

            trains = self.data[
                "uptown"
            ]

        else:

            header = "↓ Downtown"

            trains = self.data[
                "downtown"
            ]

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
            self.display_manager
            .small_font
            .getlength(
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
            # TIME COLOR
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
                self.display_manager
                .small_font
                .getlength(
                    time_text
                )
            )

            time_x = int(
                width
                - time_text_width
            )

            # ----------------------------------------------------------
            # DESTINATION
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
                    self.display_manager
                    .small_font
                    .getlength(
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
                        ImageDraw.Draw(
                            clip
                        )
                    )

                    clip_draw.text(
                        (
                            -self.scroll_offset,
                            0,
                        ),
                        destination,
                        font=(
                            self.display_manager
                            .small_font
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
            # MINUTES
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
        # PUSH FRAME TO MATRIX
        # --------------------------------------------------------------

        self.display_manager.update_display()