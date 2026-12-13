import time
import psutil

class ClientTraffic:

    def __init__(self, interface):
        self.interface = interface
        self.previous = None
        self.previous_time = None

    def sample(self):
        counters = psutil.net_io_counters(pernic=True).get(self.interface)
        if counters is None:
            return None

        now = time.monotonic()
        current = (counters.bytes_recv, counters.bytes_sent)

        if self.previous is None:
            self.previous = current
            self.previous_time = now
            return {
                "download_mbps": 0.0,
                "upload_mbps": 0.0,
            }

        dt = max(0.001, now - self.previous_time)
        down = max(0, current[0] - self.previous[0]) * 8 / dt / 1_000_000
        up = max(0, current[1] - self.previous[1]) * 8 / dt / 1_000_000

        self.previous = current
        self.previous_time = now

        return {
            "download_mbps": down,
            "upload_mbps": up,
        }
