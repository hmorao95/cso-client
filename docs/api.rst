API reference
=============

Client
------

.. autoclass:: cso.CSOClient
   :members:
   :undoc-members:
   :show-inheritance:
   :exclude-members: rate_limits

.. autofunction:: cso.client.resolve_filters

.. autofunction:: cso.client.to_wide

.. autodata:: cso.client.CUBE_RATE_LIMIT
   :no-value:

.. autodata:: cso.client.RATE_LIMIT
   :no-value:

Data objects
------------

.. autoclass:: cso.TableInfo
   :members:

.. autoclass:: cso.Dimension
   :members:

.. autoclass:: cso.SearchResult
   :members:

.. autoclass:: cso.RecentTable
   :members:

JSON-stat and time codes
------------------------

.. automodule:: cso.jsonstat
   :members:

.. automodule:: cso.periods
   :members:

Exceptions
----------

.. autoexception:: cso.CSOError
   :show-inheritance:

.. autoexception:: cso.CSOHTTPError
   :show-inheritance:

.. autoexception:: cso.CSOThrottledError
   :show-inheritance:

.. autoexception:: cso.CSORPCError
   :show-inheritance:

.. autoexception:: cso.TableNotFoundError
   :show-inheritance:

.. autoexception:: cso.BlockedError
   :show-inheritance:

Command line
------------

.. autofunction:: cso.cli.main

.. autofunction:: cso.cli.cli
