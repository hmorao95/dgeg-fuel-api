API reference
=============

Client
------

.. autoclass:: dgeg_fuel.DGEGFuel
   :members:
   :undoc-members:
   :show-inheritance:
   :exclude-members: distribution, project_url, default_base_url,
      default_timeout, rate_limit, default_rate, throttle_key, retry_policy,
      logger, error_class, key_env, key_params, key_header, key_required,
      missing_key_message, response_encoding, default_cache_ttl,
      force_user_agent, announce_each_attempt, default_connect_timeout,
      session_user_agent, live_retry_policy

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
