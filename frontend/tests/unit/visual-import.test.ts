// @vitest-environment jsdom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import VisualVideoImport from '../../src/components/workspace/VisualVideoImport.vue'
import { ReportSchema } from '../../src/api/contracts/evaluation'
vi.mock('../../src/api/client/http', () => ({ request: vi.fn() }))
import { request } from '../../src/api/client/http'
afterEach(() => vi.restoreAllMocks())
describe('optional visual input', () => {
  it('never calls the API automatically and reports missing dependencies without blocking', async () => {
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn(() => 'blob:local') })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
    vi.mocked(request).mockResolvedValue({ status: 'unavailable', reason: 'dependencies_missing', samples: [] })
    const wrapper = mount(VisualVideoImport, { props: { file: new File(['video'], 'test.mp4') } })
    expect(request).not.toHaveBeenCalled()
    await wrapper.find('input[type="checkbox"]').setValue(true)
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('文字评价可照常进行')
    expect(wrapper.emitted('changed')?.every(event => (event[0] as unknown[]).length === 0)).toBe(true)
    wrapper.unmount()
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:local')
  })
  it('requires report schema to support old reports through a default', () => {
    expect(ReportSchema.shape.visual_auxiliary.parse(undefined)).toEqual([])
  })
})
