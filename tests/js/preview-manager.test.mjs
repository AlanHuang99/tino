import { PreviewManager } from '../../tino/static/js/preview-manager.js'
import assert from 'node:assert/strict'
import test from 'node:test'

const SINGLE_PAGE = 1

class FakeNode {

  constructor(tagName) {
    this.children = []
    this.tagName = tagName.toUpperCase()
  }

  appendChild(child) {
    this.children.push(child)
  }

  replaceChildren(fragment) {
    this.children = [...fragment.children]
  }

}

const installBrowserFixture = objectUrls => {
  const original = {
    createObjectUrl: URL.createObjectURL,
    document: global.document,
    revokeObjectUrl: URL.revokeObjectURL,
  }
  const revoked = []
  global.document = {
    createDocumentFragment: () => new FakeNode('fragment'),
    createElement: tagName => new FakeNode(tagName),
  }
  URL.createObjectURL = blob => {
    assert.equal(blob.type, 'image/svg+xml')
    return objectUrls.shift()
  }
  URL.revokeObjectURL = objectUrl => revoked.push(objectUrl)

  return {
    restore: () => {
      global.document = original.document
      URL.createObjectURL = original.createObjectUrl
      URL.revokeObjectURL = original.revokeObjectUrl
    },
    revoked,
  }
}

test('renders preview SVGs as lazy image resources', () => {
  const fixture = installBrowserFixture(['blob:preview-page'])

  try {
    const preview = new FakeNode('div')

    PreviewManager._renderPages(preview, ['<svg viewBox="0 0 1 1"></svg>'])

    assert.equal(preview.children.length, SINGLE_PAGE)
    assert.equal(preview.children[0].tagName, 'IMG')
    assert.equal(preview.children[0].loading, 'lazy')
    assert.equal(preview.children[0].decoding, 'async')
    assert.equal(preview.children[0].src, 'blob:preview-page')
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
    await manager.compile()

    assert.deepEqual(fixture.revoked, ['blob:preview-before-error'])
  }
  finally {
    fixture.restore()
  }
})
