import { ReviewManager } from '../../tino/static/js/review-manager.js'
import assert from 'node:assert/strict'
import test from 'node:test'

const SINGLE_OPEN = 1

const REVIEW_IDS = [
  'btn-review',
  'btn-review-close',
  'btn-review-compose-cancel',
  'btn-review-compose-submit',
  'btn-review-new',
  'btn-review-resolved',
  'review-compose-anchor',
  'review-compose-body',
  'review-compose',
  'review-list',
  'review-panel',
]

class FakeNode {

  constructor() {
    this.listeners = new Map()
  }

  addEventListener(type, callback) {
    this.listeners.set(type, callback)
  }

  emit(type) {
    const callback = this.listeners.get(type)
    if (callback)
      callback({})
  }

}

const installDocument = () => {
  const nodes = new Map(REVIEW_IDS.map(id => [id, new FakeNode()]))
  const previousDocument = global.document
  global.document = {
    getElementById: id => nodes.get(id),
  }

  return {
    nodes,
    restore: () => {
      global.document = previousDocument
    },
  }
}

test('the review panel New comment button opens the composer', () => {
  const fixture = installDocument()

  try {
    const manager = new ReviewManager({})
    let opened = 0
    manager.openComposerFromSelection = () => {
      opened += SINGLE_OPEN
    }
    manager.bind()

    fixture.nodes.get('btn-review-new').emit('click')

    assert.equal(opened, SINGLE_OPEN)
  }
  finally {
    fixture.restore()
  }
})
