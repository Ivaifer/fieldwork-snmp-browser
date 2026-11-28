import asyncio
import concurrent.futures
import threading
from .i18n import t, explain
from PySide6.QtCore import QObject, Signal


class Bridge(QObject):
    delivered = Signal(object)

    def __init__(self):
        super().__init__()
        self.delivered.connect(self.deliver)
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.run, name="Fieldwork UDP", daemon=True)
        self.thread.start()

    def run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()
        left = asyncio.all_tasks(self.loop)
        for task in left:
            task.cancel()
        if left:
            self.loop.run_until_complete(asyncio.gather(*left, return_exceptions=True))
        self.loop.run_until_complete(self.loop.shutdown_asyncgens())
        self.loop.close()

    def deliver(self, item):
        callback, args = item
        callback(*args)

    def post(self, callback, *args):
        self.delivered.emit((callback,args))

    def submit(self, coroutine, done=None):
        future=asyncio.run_coroutine_threadsafe(coroutine,self.loop)
        if done:
            def finish(task):
                try:
                    value = task.result()
                except concurrent.futures.CancelledError:
                    self.post(done,None,t("status.stopped"))
                except Exception as exc:
                    self.post(done,None,explain(exc))
                else:
                    self.post(done,value,"")
            future.add_done_callback(finish)
        return future

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=4)

