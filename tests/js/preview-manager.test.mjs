/* eslint-disable max-classes-per-file */

import { PreviewManager } from '../../tino/static/js/preview-manager.js'
import assert from 'node:assert/strict'
import test from 'node:test'

const SINGLE_PAGE = 1

class FakeNode {

  constructor(tagName) {
    this.children = []
    this.parentElement = null
    this.tagName = tagName.toUpperCase()
  }

  appendChild(child) {
    child.parentElement = this
    this.children.push(child)
  }

  removeAttribute(name) {
    delete this[name]
  }

  replaceChildren(fragment) {
    this.children = [...fragment.children]
    this.children.forEach(child => {
      child.parentElement = this
    })
  }

}

class FakeIntersectionObserver {

  constructor(callback, options) {
    this.callback = callback
    this.disconnected = false
    this.observed = []
    this.options = options
    FakeIntersectionObserver.instances.push(this)
  }

  disconnect() {
    this.disconnected = true
  }

  observe(target) {
    this.observed.push(target)
  }

}

FakeIntersectionObserver.instances = []

const installBrowserFixture = objectUrls => {
  const original = {
    createObjectUrl: URL.createObjectURL,
    document: global.document,
    intersectionObserver: global.IntersectionObserver,
    revokeObjectUrl: URL.revokeObjectURL,
  }
  const created = []
  const revoked = []
  FakeIntersectionObserver.instances = []
  global.document = {
    createDocumentFragment: () => new FakeNode('fragment'),
    createElement: tagName => new FakeNode(tagName),
  }
  global.IntersectionObserver = FakeIntersectionObserver
  URL.createObjectURL = blob => {
    assert.equal(blob.type, 'image/svg+xml')
    const objectUrl = objectUrls.shift()
    created.push(objectUrl)
    return objectUrl
  }
  URL.revokeObjectURL = objectUrl => revoked.push(objectUrl)

  return {
    created,
    intersect: (target, isIntersecting) => {
      const observer = FakeIntersectionObserver.instances.find(
        candidate => candidate.observed.includes(target),
      )
      observer.callback([{ isIntersecting, target }])
    },
    restore: () => {
      global.document = original.document
      global.IntersectionObserver = original.intersectionObserver
      URL.createObjectURL = original.createObjectUrl
      URL.revokeObjectURL = original.revokeObjectUrl
    },
    revoked,
  }
}

test('loads preview images only when they are near the viewport', () => {
  const fixture = installBrowserFixture(['blob:preview-page'])

  try {
    const preview = new FakeNode('div')

    PreviewManager._renderPages(preview, ['<svg viewBox="0 0 1 1"></svg>'])

    assert.equal(preview.children.length, SINGLE_PAGE)
    assert.equal(preview.children[0].tagName, 'IMG')
    assert.deepEqual(fixture.created, [])
    fixture.intersect(preview.children[0], true)
    assert.equal(preview.children[0].src, 'blob:preview-page')
  }
  finally {
    fixture.restore()
  }
})

test('unloads preview images after they leave the viewport margin', () => {
  const fixture = installBrowserFixture(['blob:preview-page'])

  try {
    const preview = new FakeNode('div')

    PreviewManager._renderPages(preview, ['<svg viewBox="0 0 1 1"></svg>'])
    fixture.intersect(preview.children[0], true)
    fixture.intersect(preview.children[0], false)

    assert.equal('src' in preview.children[0], false)
    assert.deepEqual(fixture.revoked, ['blob:preview-page'])
  }
  finally {
    fixture.restore()
  }
})

test('revokes replaced preview image resources', () => {
  const fixture = installBrowserFixture([
    'blob:first-preview',
    'blob:second-preview',
  ])

  try {
    const preview = new FakeNode('div')

    PreviewManager._renderPages(preview, ['<svg></svg>'])
    fixture.intersect(preview.children[0], true)
    PreviewManager._renderPages(preview, ['<svg></svg>'])

    assert.deepEqual(fixture.revoked, ['blob:first-preview'])
  }
  finally {
    fixture.restore()
  }
})

test('revokes preview image resources when clearing the preview', () => {
  const fixture = installBrowserFixture(['blob:preview-to-clear'])

  try {
    const preview = new FakeNode('div')
    const manager = new PreviewManager({ els: { previewPage: preview } })

    PreviewManager._renderPages(preview, ['<svg></svg>'])
    fixture.intersect(preview.children[0], true)
    manager.clear()

    assert.deepEqual(fixture.revoked, ['blob:preview-to-clear'])
  }
  finally {
    fixture.restore()
  }
})

test('revokes preview image resources when compilation fails', async() => {
  const fixture = installBrowserFixture(['blob:preview-before-error'])

  try {
    const preview = new FakeNode('div')
    const manager = new PreviewManager({
      api: { compile: () => Promise.reject(new Error('compile failed')) },
      bucket: 'research',
      currentFile: 'manuscript.typ',
      els: { previewPage: preview },
      pinnedPreview: null,
    })

    PreviewManager._renderPages(preview, ['<svg></svg>'])
    fixture.intersect(preview.children[0], true)
    await manager.compile()

    assert.deepEqual(fixture.revoked, ['blob:preview-before-error'])
  }
  finally {
    fixture.restore()
  }
})
