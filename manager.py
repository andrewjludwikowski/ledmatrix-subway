"""
NYC Subway Plugin for LEDMatrix

Displays real-time NYC subway arrivals using the nyct-gtfs package.

Scrolling uses LEDMatrix's native ScrollHelper, matching the high-FPS
scrolling architecture used by the official Stock & Crypto Ticker plugin.
"""

import time
from datetime import datetime
from typing import Any, Dict

from PIL import Image, ImageDraw
from nyct_gtfs import NYCTFeed

from src.common import ScrollHelper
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

        self.subway_station = str(config.get("station_name", "2 Av"))
        self.uptown_id = str(config.get("uptown_id", "F14N"))
        self.downtown_id = str(config.get("downtown_id", "F14S"))
        self.default_name = str(config.get("default_name", ""))
        self.update_interval = float(config.get("update_interval", 10))
        self.view_duration = float(config.get("view_duration", 5))
        self.feed_line = str(config.get("feed_line", "F"))

        # Match the stock ticker's scrolling model:
        # 1 pixel every 0.02 sec = 50 pixels/sec.
        self.scroll_speed = float(config.get("scroll_speed", 1.0))
        self.scroll_delay = float(config.get("scroll_delay", 0.02))
        self.target_fps = float(config.get("target_fps", 100))
        self.scroll_gap = int(config.get("scroll_gap", 8))

        # This flag is important. LEDMatrix's display controller looks for it
        # and enables its high-FPS display loop while this plugin is active.
        self.enable_scrolling = True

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

        # Each train row gets its own ScrollHelper because the destination
        # strings can have different lengths.
        self.row_scroll_states = {
            0: None,
            1: None,
        }

        self.logger.info(
            "NYC Subway plugin initialized: "
            "station=%s, uptown=%s, downtown=%s, feed=%s",
            self.subway_station,
            self.uptown_id,
            self.downtown_id,
            self.feed_line,
        )

    # ------------------------------------------------------------------
    # SCROLLING
    # ------------------------------------------------------------------

    def _reset_scroll_helpers(self) -> None:
        """Discard row scroll state so each direction starts cleanly."""
        self.row_scroll_states = {
            0: None,
            1: None,
        }

    def _create_row_scroll_helper(
        self,
        row_index: int,
        destination: str,
        destination_width: int,
        available_width: int,
        clip_height: int,
    ) -> ScrollHelper:
        """
        Build a native LEDMatrix ScrollHelper for one destination row.
        """

        # A small blank gap makes the wrap-around easier to read.
        scrolling_width = max(
            destination_width + self.scroll_gap,
            available_width + 1,
        )

        scrolling_image = Image.new(
            "RGB",
            (scrolling_width, clip_height),
            (0, 0, 0),
        )

        draw = ImageDraw.Draw(scrolling_image)

        # Match the crisp LED-matrix text rendering used by official plugins.
        draw.fontmode = "1"

        draw.text(
            (0, 0),
            destination,
            font=self.display_manager.small_font,
            fill=(255, 255, 255),
        )

        helper = ScrollHelper(
            available_width,
            clip_height,
            self.logger,
        )

        # Stock plugin converts its default 1px / 0.02 sec settings to
        # pixels per second for ScrollHelper.
        pixels_per_second = (
            self.scroll_speed / self.scroll_delay
            if self.scroll_delay > 0
            else self.scroll_speed * 100
        )

        helper.set_scroll_speed(pixels_per_second)
        helper.set_scroll_delay(self.scroll_delay)

        if hasattr(helper, "set_target_fps"):
            helper.set_target_fps(self.target_fps)
        else:
            helper.target_fps = max(30.0, min(200.0, self.target_fps))
            helper.frame_time_target = 1.0 / helper.target_fps

        # We manage looping ourselves for each train row.
        if hasattr(helper, "set_dynamic_duration_settings"):
            helper.set_dynamic_duration_settings(
                enabled=False,
                min_duration=1,
                max_duration=300,
                buffer=0.0,
            )

        helper.set_scrolling_image(scrolling_image)
        helper.reset_scroll()

        self.row_scroll_states[row_index] = {
            "helper": helper,
            "destination": destination,
            "available_width": available_width,
            "clip_height": clip_height,
        }

        return helper

    def _get_row_scroll_helper(
        self,
        row_index: int,
        destination: str,
        destination_width: int,
        available_width: int,
        clip_height: int,
    ) -> ScrollHelper:
        """
        Return the existing row helper or rebuild it if the text/layout changed.
        """

        state = self.row_scroll_states.get(row_index)

        needs_rebuild = (
            state is None
            or state["destination"] != destination
            or state["available_width"] != available_width
            or state["clip_height"] != clip_height
        )

        if needs_rebuild:
            return self._create_row_scroll_helper(
                row_index=row_index,
                destination=destination,
                destination_width=destination_width,
                available_width=available_width,
                clip_height=clip_height,
            )

        return state["helper"]

    # ------------------------------------------------------------------
    # DATA
    # ------------------------------------------------------------------

    def update(self) -> None:
        """Fetch current NYC subway realtime arrival data."""

        now = time.time()

        if now - self.last_fetch < self.update_interval:
            return

        self.last_fetch = now

        try:
            if self.feed is None:
                self.feed = NYCTFeed(self.feed_line)
            else:
                self.feed.refresh()

            uptown = []
            downtown = []

            current_time = datetime.now()

            for train in self.feed.trips:
                route_id = train.route_id or self.feed_line

                destination = (
                    train.headsign_text
                    or self.default_name
                    or "Unknown"
                )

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

                    if getattr(arrival, "tzinfo", None) is not None:
                        current = datetime.now(arrival.tzinfo)
                    else:
                        current = current_time

                    delta_seconds = (
                        arrival - current
                    ).total_seconds()

                    minutes = int(delta_seconds / 60)

                    if minutes < 0 or minutes > 30:
                        continue

                    train_data = (
                        minutes,
                        destination,
                        route_id,
                    )

                    if stop_id == self.uptown_id:
                        uptown.append(train_data)
                    elif stop_id == self.downtown_id:
                        downtown.append(train_data)

            new_uptown = self._clean_arrivals(uptown)
            new_downtown = self._clean_arrivals(downtown)

            # Rebuild a row's scrolling image only if its actual destination
            # changed. Minute changes alone do not require a full reset.
            old_destinations = {
                "uptown": [
                    train[1]
                    for train in self.data.get("uptown", [])
                ],
                "downtown": [
                    train[1]
                    for train in self.data.get("downtown", [])
                ],
            }

            self.data["uptown"] = new_uptown
            self.data["downtown"] = new_downtown

            current_list = (
                new_uptown
                if self.view == "uptown"
                else new_downtown
            )

            old_list = old_destinations.get(self.view, [])

            new_destinations = [
                train[1]
                for train in current_list
            ]

            if old_list != new_destinations:
                self._reset_scroll_helpers()

            self.logger.debug(
                "Subway update complete: %d uptown trains, %d downtown trains",
                len(self.data["uptown"]),
                len(self.data["downtown"]),
            )

        except Exception as exc:
            self.logger.exception(
                "Error updating NYC Subway data: %s",
                exc,
            )

    def _clean_arrivals(self, arrivals):
        """Sort arrivals, remove duplicates, and keep the next two."""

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

        line = str(line).strip().upper()

        if line in ("B", "D", "F", "M"):
            fill = orange
            text_color = white

        elif line in ("A", "C", "E"):
            fill = blue
            text_color = white

        elif line in ("4", "5", "6"):
            fill = green
            text_color = white

        elif line in ("1", "2", "3"):
            fill = red
            text_color = white

        elif line == "7":
            fill = purple
            text_color = white

        elif line in ("L", "S"):
            fill = gray
            text_color = white

        elif line in ("J", "Z"):
            fill = brown
            text_color = white

        elif line in ("N", "Q", "R", "W"):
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

        if now - self.last_view_switch >= self.view_duration:
            self.view = (
                "downtown"
                if self.view == "uptown"
                else "uptown"
            )

            self.last_view_switch = now
            self._reset_scroll_helpers()
            force_clear = True

        if force_clear:
            self.display_manager.clear()

        matrix = self.display_manager.matrix
        width = matrix.width

        if self.view == "uptown":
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

        station_width = (
            self.display_manager
            .small_font
            .getlength(self.subway_station)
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
        clip_height = 8

        any_scrolling = False

        if not trains:
            self.display_manager.draw_text(
                "No trains",
                x=2,
                y=14,
                color=(150, 150, 150),
                small_font=True,
            )

        for row_index, (
            minutes,
            destination,
            line,
        ) in enumerate(trains):

            if minutes <= 2:
                time_color = (255, 0, 0)
            elif minutes <= 5:
                time_color = (255, 200, 0)
            else:
                time_color = (0, 255, 0)

            # Route bullet
            self._draw_logo(
                line=line,
                x=logo_x,
                y=y - 2,
                size=11,
            )

            # Arrival time
            time_text = f"{minutes} min"

            time_text_width = int(
                self.display_manager
                .small_font
                .getlength(time_text)
            )

            time_x = int(
                width - time_text_width
            )

            # Destination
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
                    .getlength(destination)
                )

                if destination_width <= available_width:
                    # Short destinations remain stationary.
                    self.row_scroll_states[row_index] = None

                    self.display_manager.draw_text(
                        destination,
                        x=destination_x,
                        y=y,
                        color=(255, 255, 255),
                        small_font=True,
                    )

                else:
                    any_scrolling = True

                    helper = self._get_row_scroll_helper(
                        row_index=row_index,
                        destination=destination,
                        destination_width=destination_width,
                        available_width=available_width,
                        clip_height=clip_height,
                    )

                    # Same core scrolling calls used by the Stocks plugin.
                    helper.update_scroll_position()

                    visible_portion = (
                        helper.get_visible_portion()
                    )

                    if visible_portion is not None:
                        self.display_manager.image.paste(
                            visible_portion,
                            (
                                destination_x,
                                y,
                            ),
                        )

                    # Loop the marquee after a complete pass.
                    if (
                        hasattr(helper, "is_scroll_complete")
                        and helper.is_scroll_complete()
                    ):
                        helper.reset_scroll()

            # Minutes
            self.display_manager.draw_text(
                time_text,
                x=time_x,
                y=y,
                color=time_color,
                small_font=True,
            )

            y += row_spacing

        # Tell LEDMatrix that this display needs the high-FPS scrolling loop.
        self.display_manager.set_scrolling_state(any_scrolling)

        if hasattr(
            self.display_manager,
            "process_deferred_updates",
        ):
            self.display_manager.process_deferred_updates()

        self.display_manager.update_display()