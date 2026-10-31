API reference
=============

Client
------

.. autoclass:: dgeg_fuel.DGEGFuel
   :members:
   :undoc-members:
   :show-inheritance:

Data objects
------------

.. autoclass:: dgeg_fuel.Station
   :no-members:

Exceptions
----------

.. autoexception:: dgeg_fuel.DGEGError
   :show-inheritance:

Constants
---------

.. data:: dgeg_fuel.EARLIEST_DAILY_AVERAGE

   The first date of the daily-average history (2008-11-18), as a
   :class:`datetime.date`. The older fuel grades start here but report zero
   stations until 2009-12-21; see :doc:`usage`.

Command line
------------

.. autofunction:: dgeg_fuel.main
