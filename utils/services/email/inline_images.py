"""
Inline (``cid:``) images for templated emails.

Uploaded media lives in a private R2 bucket in production, so a stored file has
no public URL: ``FieldFile.url`` is a presigned link that expires (an hour by
default) and an email can be opened days later. Instead of linking to the file,
the sender declares it here and ``AutomatedEmailService`` reads the bytes
through the storage when the email is built and attaches them inline. The
template keeps using ``<img src="{{ company_logo }}">``; the value becomes
``cid:company_logo``.

Declarations travel inside ``context_data`` so they survive Celery's JSON
serialisation: only the storage name is sent, never the bytes.
"""

import logging
import mimetypes

from django.core.files.storage import default_storage

logger = logging.getLogger('email_service')

INLINE_IMAGES_KEY = '_inline_images'


def add_inline_stored_image(context, key, field_file):
    """Make ``context[key]`` an inline copy of ``field_file``.

    ``field_file`` must be on the default storage (every model ImageField here
    is). An empty field sets ``context[key]`` to ``''`` so templates fall back
    to their no-logo branch. Returns ``context`` for chaining.
    """
    name = getattr(field_file, 'name', None) if field_file else None
    if not name:
        context[key] = ''
        return context
    context[key] = f'cid:{key}'
    context.setdefault(INLINE_IMAGES_KEY, {})[key] = name
    return context


def resolve_inline_images(context_data, cache=None):
    """Read the images ``context_data`` declares.

    Returns ``(context, images)``: a copy of the context without the
    declaration, and a list of ``(cid, bytes, subtype)``. An image that cannot
    be read is dropped and its context key blanked, so the template shows its
    fallback instead of a broken image. ``cache`` (a dict) lets a bulk send read
    each file once.
    """
    if not context_data or INLINE_IMAGES_KEY not in context_data:
        return context_data, []

    context = dict(context_data)
    declared = context.pop(INLINE_IMAGES_KEY) or {}
    images = []
    for cid, name in declared.items():
        content = cache.get(name) if cache is not None else None
        if content is None:
            try:
                with default_storage.open(name, 'rb') as handle:
                    content = handle.read()
            except Exception:
                logger.warning('Could not read inline email image %s', name, exc_info=True)
                content = b''
            if cache is not None:
                cache[name] = content
        if not content:
            context[cid] = ''
            continue
        mime_type = mimetypes.guess_type(name)[0] or 'image/png'
        subtype = mime_type.split('/', 1)[1] if mime_type.startswith('image/') else 'png'
        images.append((cid, content, subtype))
    return context, images
