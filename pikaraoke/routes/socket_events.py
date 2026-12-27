"""Socket.IO event handlers for BehmKaraoke."""

import logging

from flask import request

from pikaraoke.lib.current_app import get_karaoke_instance

# Track connected splash screen clients and the elected master
splash_connections = set()
master_splash_id = None


def setup_socket_events(socketio):
    """Register Socket.IO event handlers.

    Args:
        socketio: The SocketIO instance.
    """

    def current_song_event(url: str | None) -> bool:
        """Whether a playback event comes from a TV screen and is about this song.

        Events lag behind skips by seconds, and any phone can open a socket.
        """
        now_playing_url = get_karaoke_instance().playback_controller.now_playing_url
        return (
            request.sid in splash_connections
            and now_playing_url is not None
            and url == now_playing_url
        )

    @socketio.on("end_song")
    def end_song(reason: str | None = None, url: str | None = None) -> None:
        """The TV screen finished a song, or could not play it."""
        if current_song_event(url):
            get_karaoke_instance().playback_controller.end_song(reason)

    @socketio.on("start_song")
    def start_song(url: str | None = None) -> None:
        """The TV screen began playing a song."""
        if current_song_event(url):
            get_karaoke_instance().playback_controller.start_song()

    @socketio.on("clear_notification")
    def clear_notification() -> None:
        """Handle clear_notification WebSocket event to dismiss notifications."""
        k = get_karaoke_instance()
        k.reset_now_playing_notification()

    @socketio.on("register_splash")
    def register_splash(window: str | None = None) -> None:
        """Register a performer screen and tell each whether it is the master.

        Only the master makes sound, and the others follow its position. The host's
        own window always is it, whatever order the screens opened in.
        """
        global master_splash_id
        sid = request.sid
        splash_connections.add(sid)
        logging.info(f"Splash screen registered: {sid}")

        previous = master_splash_id
        if previous in (None, sid) or window == "main":
            master_splash_id = sid
            if previous not in (None, sid):
                socketio.emit("splash_role", "slave", room=previous)
            socketio.emit("splash_role", "master", room=sid)
            logging.info(f"Master splash screens assigned: {sid}")
        else:
            socketio.emit("splash_role", "slave", room=sid)
            logging.info(f"Slave splash screens assigned: {sid}")

    @socketio.on("can_shift_key")
    def handle_can_shift_key(able: bool) -> None:
        """Note whether the master splash screen can change key without a restart."""
        if request.sid == master_splash_id:
            get_karaoke_instance().playback_controller.can_shift_key = bool(able)

    @socketio.on("playback_position")
    def handle_playback_position(position: float) -> None:
        """Handle playback_position WebSocket event from the master splash screen.

        Args:
            position: Current playback position in seconds.
        """
        global master_splash_id
        sid = request.sid
        if sid == master_splash_id:
            k = get_karaoke_instance()
            if not k.playback_controller.is_playing:
                return  # a last report from the song that was just skipped
            k.playback_controller.now_playing_position = position
            # Broadcast position to all other splash screens (slaves)
            socketio.emit("playback_position", position, include_self=False)

    @socketio.on("disconnect")
    def handle_disconnect() -> None:
        """Handle Socket.IO client disconnection and manage splash role handover."""
        global master_splash_id
        sid = request.sid
        if sid in splash_connections:
            splash_connections.remove(sid)
            logging.info(f"Splash screen disconnected: {sid}")
            if sid == master_splash_id:
                master_splash_id = None
                logging.info("Master splash disconnected, electing new master")
                if splash_connections:
                    # Elect new master from remaining connections
                    new_master = next(iter(splash_connections))
                    master_splash_id = new_master
                    socketio.emit("splash_role", "master", room=new_master)
                    logging.info(f"New master splash elected: {new_master}")
