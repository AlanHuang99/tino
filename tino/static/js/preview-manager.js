import { SINGLE_ITEM, ZOOM_MAX, ZOOM_MIN, ZOOM_STEP, escapeHtml } from './constants.js'

const DEFAULT_PAGE_HEIGHT = 842
const DEFAULT_PAGE_WIDTH = 595
const PREVIEW_ROOT_MARGIN = '100% 0px'
const VIEW_BOX_RE = new RegExp(
  String.raw`\bviewBox\s*=\s*["']\s*[-+0-9.eE]+\s+`
    + String.raw`[-+0-9.eE]+\s+(?<width>[-+0-9.eE]+)\s+`
    + String.raw`(?<height>[-+0-9.eE]+)\s*["']`,
  'u',
)

const _previewResources = new WeakMap()

/**
 * Manages preview rendering and zoom controls.
 */

export class PreviewManager {

  /** @param {TinoApp} app - Main application instance. */

  constructor(app) {
    this.app = app
  }

  /** The file the preview renders: the pinned file, else the active file. */

  get target() {
    return this.app.pinnedPreview || this.app.currentFile
  }

  /**
   * Compile the preview target (the pinned file when one is pinned, otherwise
   * the current file) and render its SVG pages in the preview pane.
   */

  async update() {
    const isTyp = this.target && this.target.endsWith('.typ')
    this._renderPinControls()
    document.getElementById('btn-pdf')
      .classList.toggle('hidden', !isTyp)
    if (isTyp)
      await this.compile()
    else
      this.clear()
  }

  /** Pin the preview to the current .typ file, or unpin if already pinned. */

  togglePin() {
    if (this.app.pinnedPreview)
      this.app.pinnedPreview = null
    else if (this.app.currentFile && this.app.currentFile.endsWith('.typ'))
      this.app.pinnedPreview = this.app.currentFile
    this.update()
  }

  /** Sync the pin button and pinned-file label with the current pin state. */

  _renderPinControls() {
    const pinned = this.app.pinnedPreview
    const cur = this.app.currentFile
    const canPin = Boolean(pinned) || Boolean(cur && cur.endsWith('.typ'))
    const btn = document.getElementById('btn-pin-preview')
    btn.classList.toggle('hidden', !canPin)
    btn.classList.toggle('active', Boolean(pinned))
    btn.title = PreviewManager._pinTitle(pinned)
    PreviewManager._renderPinLabel(pinned)
  }

  static _pinTitle(pinned) {
    if (pinned)
      return `Preview pinned to ${pinned} — click to unpin`
    return 'Pin preview to this file'
  }

  static _renderPinLabel(pinned) {
    const label = document.getElementById('preview-pin-label')
    label.classList.toggle('hidden', !pinned)
    if (pinned) {
      // Show only the filename; the full path lives in the hover tooltip.
      label.textContent = pinned.split('/').pop()
      label.title = pinned
    }
  }

  /** Show a placeholder when the current file has no preview. */

  clear() {
    PreviewManager._revokePages(this.app.els.previewPage)
    this.app.els.previewPage.innerHTML =
      '<p class="preview-empty">No preview available for this file.</p>'
  }

  /** Compile the current .typ file via the API and render SVG pages. */

  async compile() {
    if (!this.app.bucket || !this.target)
      return
    this._renderGen = (this._renderGen || 0) + SINGLE_ITEM
    const gen = this._renderGen
    const preview = this.app.els.previewPage
    try {
      const result = await this.app.api.compile(this.app.bucket, this.target)
      if (gen === this._renderGen)
        PreviewManager._renderPages(preview, result.pages)
    }
    catch (err) {
      if (gen === this._renderGen) {
        PreviewManager._revokePages(preview)
        preview.innerHTML =
          `<pre class="preview-error">${escapeHtml(err.message)}</pre>`
      }
    }
  }

  /** Build fixed-size SVG placeholders and load only pages near the viewport. */

  static _renderPages(preview, pages) {
    PreviewManager._revokePages(preview)
    const fragment = document.createDocumentFragment()
    const resources = new Map()
    pages.forEach((svg, index) => {
      const page = PreviewManager._createPage(svg, index)
      resources.set(page, { objectUrl: null, svg })
      fragment.appendChild(page)
    })
    preview.replaceChildren(fragment)
    const observer = PreviewManager._observePages(preview, resources)
    _previewResources.set(preview, { observer, resources })
  }

  static _createPage(svg, index) {
    const page = document.createElement('img')
    const size = PreviewManager._pageSize(svg)
    page.alt = `Preview page ${index + SINGLE_ITEM}`
    page.className = 'preview-svg-page'
    page.decoding = 'async'
    page.height = size.height
    page.width = size.width
    return page
  }

  static _pageSize(svg) {
    const match = VIEW_BOX_RE.exec(svg)
    if (!match)
      return { height: DEFAULT_PAGE_HEIGHT, width: DEFAULT_PAGE_WIDTH }
    const width = Number.parseFloat(match.groups.width)
    const height = Number.parseFloat(match.groups.height)
    if (!Number.isFinite(width) || !Number.isFinite(height)
      || width <= 0 || height <= 0)
      return { height: DEFAULT_PAGE_HEIGHT, width: DEFAULT_PAGE_WIDTH }
    return { height, width }
  }

  static _observePages(preview, resources) {
    if (typeof IntersectionObserver !== 'function') {
      resources.forEach((resource, page) => {
        PreviewManager._setPageVisible(page, resource, true)
      })
      return null
    }
    const observer = new IntersectionObserver(entries => {
      entries.forEach(entry => {
        const resource = resources.get(entry.target)
        if (resource)
          PreviewManager._setPageVisible(entry.target, resource, entry.isIntersecting)
      })
    }, { root: preview.parentElement, rootMargin: PREVIEW_ROOT_MARGIN })
    resources.forEach((_resource, page) => observer.observe(page))
    return observer
  }

  static _setPageVisible(page, resource, visible) {
    if (visible && !resource.objectUrl) {
      resource.objectUrl = URL.createObjectURL(
        new Blob([resource.svg], { type: 'image/svg+xml' }),
      )
      page.src = resource.objectUrl
    }
    else if (!visible && resource.objectUrl) {
      page.removeAttribute('src')
      URL.revokeObjectURL(resource.objectUrl)
      resource.objectUrl = null
    }
  }

  static _revokePages(preview) {
    const state = _previewResources.get(preview)
    if (!state)
      return
    if (state.observer)
      state.observer.disconnect()
    state.resources.forEach((resource, page) => {
      PreviewManager._setPageVisible(page, resource, false)
    })
    _previewResources.delete(preview)
  }

  /** Download the current .typ file as a compiled PDF. */

  downloadPdf() {
    if (!this.app.bucket || !this.target)
      return
    const slug = encodeURIComponent(this.app.bucket)
    const path = this.target
    const url = `/api/buckets/${slug}/compile/pdf/${path}`
    const link = document.createElement('a')
    link.href = url
    link.download = ''
    link.click()
  }

  /** Bind zoom in/out and PDF download buttons. */

  bindZoom() {
    const {previewPage, zoomLabel} = this.app.els

    document.getElementById('btn-zoom-in')
      .addEventListener('click', () => {
        if (this.app.zoom < ZOOM_MAX) {
          this.app.zoom += ZOOM_STEP
          previewPage.style.transform =
            `scale(${this.app.zoom / 100})`
          zoomLabel.textContent = `${this.app.zoom}%`
        }
      })

    document.getElementById('btn-zoom-out')
      .addEventListener('click', () => {
        if (this.app.zoom > ZOOM_MIN) {
          this.app.zoom -= ZOOM_STEP
          previewPage.style.transform =
            `scale(${this.app.zoom / 100})`
          zoomLabel.textContent = `${this.app.zoom}%`
        }
      })

    document.getElementById('btn-pdf')
      .addEventListener('click', () => this.downloadPdf())

    document.getElementById('btn-pin-preview')
      .addEventListener('click', () => this.togglePin())
  }

}
