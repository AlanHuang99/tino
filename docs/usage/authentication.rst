.. _Authentication:

🔐 Authentication
=================

OIDC
----

TINO uses OpenID Connect (OIDC) for authentication and interactive logins.

Click **Login with SSO** on the login page to be redirected to your identity provider. After a successful login you are returned to the editor.

To sign out, click the **Logout** button in the top-right corner of the toolbar.

.. seealso::

    Also have a look at the :ref:`Access control <usage/buckets:Access control>`, and :ref:`OIDC integration <operations/deployment:oidc>`.

Cloudflare Access
-----------------

An instance can use a Cloudflare Access self-hosted application instead of TINO's interactive OIDC login. In this mode, Cloudflare performs the browser login and TINO validates the signed application token on every protected HTTP request and WebSocket connection.

The verified email address becomes both the TINO username and email. It is normalized to lowercase, every user receives the ``collaborators`` group, and addresses listed in :attr:`TINO_ADMIN_EMAILS <tino.config.TINO_ADMIN_EMAILS>` also receive the configured administrator groups.

Cloudflare Access mode does not create a TINO account or password. To add or remove a collaborator, edit the exact-email Cloudflare Access policy and revoke that user's Access session when removing access.

The toolbar logout action clears the Cloudflare Access session through ``/cdn-cgi/access/logout``.

API keys
--------

Interactive users sign in through the browser, but automation — CI pipelines and scripts — cannot complete the OIDC login flow.

For these clients TINO issues **API keys**: static bearer tokens that grant scoped access to the :ref:`REST API`.

.. note::

    Only token *hashes* are stored, so a leaked ``api_keys.yml`` exposes no usable credentials.

Creating a key
~~~~~~~~~~~~~~

Administrators manage keys from the **API Keys** button in the toolbar.

Click **New Key**, give it a descriptive label, and add one row per bucket and :ref:`role <usage/buckets:Access control>` the key may access.

.. important::

    On create the token is shown **once**. Copy it immediately, as it cannot be retrieved again.

Using a key
~~~~~~~~~~~

Send the token in the ``Authorization`` header of every request:

.. code-block:: console

    $ curl -H "Authorization: Bearer tino_…" \
        https://tino.example.com/api/buckets/<slug>/files

A key can only reach the buckets it was granted, with exactly the assigned role — independent of any OIDC group — and can never act as an administrator.

Revoking a key
~~~~~~~~~~~~~~

Open the **API Keys** dialog and delete the key.

MCP
---

The :ref:`MCP server <MCP server>` authenticates AI agents via **OAuth 2.0** using `CIMD <https://datatracker.ietf.org/doc/draft-ietf-oauth-client-id-metadata-document/>`_.

When an MCP client connects, it opens a browser for the user to log in via the same OIDC provider TINO already uses. Every tool then runs **as that user**; the agent can only access buckets the user's group memberships allow.

.. important::

    MCP clients always authenticate via OAuth. The OIDC provider must be able to act as a `CIMD`_-capable MCP authorisation server (see :ref:`MCP integration <operations/deployment:mcp>`).

    Static :ref:`API keys <usage/authentication:API keys>` are deliberately **not accepted** by the MCP server — those are for automating the REST API.
