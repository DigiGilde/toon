import { mount } from '@vue/test-utils';
import { describe, expect, it } from 'vitest';
import { defineComponent, h } from 'vue';

import { useSiteGroup } from './siteGroup';

describe('useSiteGroup', () => {
  it('refuses to run outside a site page', () => {
    const Probe = defineComponent({
      setup() {
        useSiteGroup();
        return () => h('div');
      },
    });

    expect(() => mount(Probe)).toThrow('useSiteGroup needs a site page around it');
  });
});
