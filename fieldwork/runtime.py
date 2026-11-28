import asyncio
import concurrent.futures
import threading
from .i18n import t, explain
from PySide6.QtCore import QObject, Signal


class Job(concurrent.futures.Future):
    """Cancel the operation, then report its actual outcome after cleanup."""
    def __init__(self,loop):
        super().__init__()
        self.loop,self.operation,self.cancel_requested=loop,None,False

    def cancel(self):
        if self.done():
            return False
        self.cancel_requested=True
        self.loop.call_soon_threadsafe(self.request_cancel)
        return True

    def request_cancel(self):
        if self.operation is not None:
            self.operation.cancel()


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
        future=Job(self.loop)
        def finish(task):
            try:
                value=task.result()
            except asyncio.CancelledError:
                concurrent.futures.Future.cancel(future)
                if done:self.post(done,None,t("status.stopped"))
            except Exception as exc:
                future.set_exception(exc)
                if done:self.post(done,None,explain(exc))
            else:
                future.set_result(value)
                if done:self.post(done,value,"")
        def start():
            future.operation=self.loop.create_task(coroutine)
            future.operation.add_done_callback(finish)
            if future.cancel_requested:
                future.request_cancel()
        self.loop.call_soon_threadsafe(start)
        return future

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=4)

