(() => {
  const mainEl = document.querySelector('main');
  const reportKey = mainEl ? (mainEl.dataset.reportKey || 'report') : 'report';
  const resetters = [];

  // 1. Existing [data-lesson] blocks (layered_example, math_steps, quiz_choice tabs, step_walkthrough, relation_explorer, spot_and_fix, cloze_practice tabs)
  document.querySelectorAll('[data-lesson]').forEach(lesson => {
    const tablist = lesson.querySelector('[data-lesson-tabs]');
    if (tablist) {
      const tabs = [...tablist.querySelectorAll('[role="tab"]')];
      const panels = tabs.map(tab => document.getElementById(tab.getAttribute('aria-controls')));
      const nav = lesson.querySelector('[data-walkthrough-nav]');
      const prevBtn = nav ? nav.querySelector('[data-walkthrough-prev]') : null;
      const nextBtn = nav ? nav.querySelector('[data-walkthrough-next]') : null;
      const counter = nav ? nav.querySelector('[data-walkthrough-counter]') : null;
      let activeIndex = 0;
      const selectTab = (next, focus = false) => {
        activeIndex = Math.max(0, Math.min(tabs.length - 1, next));
        tabs.forEach((tab, i) => {
          const selected = activeIndex === i;
          tab.setAttribute('aria-selected', String(selected));
          tab.tabIndex = selected ? 0 : -1;
          if (panels[i]) panels[i].hidden = !selected;
        });
        if (counter) counter.textContent = `${activeIndex + 1} / ${tabs.length}`;
        if (prevBtn) prevBtn.disabled = activeIndex === 0;
        if (nextBtn) nextBtn.disabled = activeIndex === tabs.length - 1;
        lesson.dispatchEvent(new CustomEvent('lesson-tab-change'));
        if (focus && tabs[activeIndex]) tabs[activeIndex].focus();
      };
      tabs.forEach((tab, i) => {
        if (panels[i]) {
          panels[i].setAttribute('role', 'tabpanel');
          panels[i].setAttribute('aria-labelledby', tab.id);
          panels[i].tabIndex = 0;
        }
        tab.addEventListener('click', () => selectTab(i));
        tab.addEventListener('keydown', event => {
          const next = {
            ArrowLeft: (i - 1 + tabs.length) % tabs.length,
            ArrowRight: (i + 1) % tabs.length,
            Home: 0,
            End: tabs.length - 1,
          }[event.key];
          if (next === undefined) return;
          event.preventDefault();
          selectTab(next, true);
        });
      });
      if (prevBtn) prevBtn.addEventListener('click', () => selectTab(activeIndex - 1));
      if (nextBtn) nextBtn.addEventListener('click', () => selectTab(activeIndex + 1));
      selectTab(0);
      tablist.hidden = false;
      if (nav) nav.hidden = false;
      if (lesson.closest('.block-math_steps, .block-step_walkthrough')) {
        resetters.push(() => selectTab(0));
      }
    }
    if (lesson.hasAttribute('data-layered-example')) {
      const controls = lesson.querySelector('[data-layer-controls]');
      const buttons = [...lesson.querySelectorAll('[data-layer-choice]')];
      const words = [...lesson.querySelectorAll('[data-word-layer]')];
      const notes = [...lesson.querySelectorAll('[data-layer-note]')];
      const selectLayer = selected => {
        buttons.forEach((button, index) => button.setAttribute('aria-pressed', String(index === selected)));
        words.forEach(word => {
          const first = word.dataset.wordLayer;
          const active = first !== '' && Number(first) <= selected;
          word.classList.toggle('lesson-word-active', active);
          word.classList.toggle('lesson-word-dim', first !== '' && !active);
        });
        notes.forEach(note => { note.hidden = Number(note.dataset.layerNote) !== selected; });
      };
      buttons.forEach((button, index) => button.addEventListener('click', () => selectLayer(index)));
      selectLayer(0);
      if (controls) controls.hidden = false;
      resetters.push(() => selectLayer(0));
    }
  });

  // 2. Flashcard decks
  document.querySelectorAll('[data-flashcard-deck]').forEach(deck => {
    const toolbar = deck.querySelector('[data-flashcard-toolbar]');
    const toggleAll = deck.querySelector('[data-flashcard-toggle-all]');
    const cards = [...deck.querySelectorAll('[data-flashcard]')];
    const setCardAnswer = (card, open) => {
      const btn = card.querySelector('[data-flashcard-answer-btn]');
      const box = card.querySelector('[data-flashcard-answer]');
      if (!btn || !box) return;
      box.hidden = !open;
      btn.setAttribute('aria-expanded', String(open));
      btn.textContent = open ? btn.dataset.labelHide : btn.dataset.labelShow;
    };
    const syncToggleAll = () => {
      if (!toggleAll) return;
      const allOpen = cards.length > 0 && cards.every(card => {
        const box = card.querySelector('[data-flashcard-answer]');
        return box && !box.hidden;
      });
      toggleAll.setAttribute('aria-pressed', String(allOpen));
      toggleAll.textContent = allOpen ? toggleAll.dataset.labelHide : toggleAll.dataset.labelShow;
    };
    cards.forEach(card => {
      const hintBtn = card.querySelector('[data-flashcard-hint-btn]');
      const hintBox = card.querySelector('[data-flashcard-hint]');
      if (hintBtn && hintBox) {
        hintBtn.addEventListener('click', () => {
          const open = hintBox.hidden;
          hintBox.hidden = !open;
          hintBtn.setAttribute('aria-expanded', String(open));
          hintBtn.textContent = open ? hintBtn.dataset.labelHide : hintBtn.dataset.labelShow;
        });
      }
      const ansBtn = card.querySelector('[data-flashcard-answer-btn]');
      const ansBox = card.querySelector('[data-flashcard-answer]');
      if (ansBtn && ansBox) {
        ansBtn.addEventListener('click', () => {
          setCardAnswer(card, ansBox.hidden);
          syncToggleAll();
        });
      }
    });
    if (toggleAll) {
      toggleAll.addEventListener('click', () => {
        const nextOpen = toggleAll.getAttribute('aria-pressed') !== 'true';
        cards.forEach(card => setCardAnswer(card, nextOpen));
        syncToggleAll();
      });
    }
    if (toolbar) toolbar.hidden = false;
    resetters.push(() => {
      cards.forEach(card => {
        setCardAnswer(card, false);
        const hintBtn = card.querySelector('[data-flashcard-hint-btn]');
        const hintBox = card.querySelector('[data-flashcard-hint]');
        if (hintBtn && hintBox) {
          hintBox.hidden = true;
          hintBtn.setAttribute('aria-expanded', 'false');
          hintBtn.textContent = hintBtn.dataset.labelShow;
        }
      });
      syncToggleAll();
    });
  });

  // 3. Quiz choice
  document.querySelectorAll('[data-quiz]').forEach(quiz => {
    quiz.querySelectorAll('[data-quiz-item]').forEach(item => {
      const answerIndex = Number(item.dataset.answerIndex);
      const options = [...item.querySelectorAll('[data-quiz-option]')];
      const feedback = item.querySelector('[data-quiz-feedback]');
      const status = item.querySelector('[data-quiz-status]');
      const explanation = item.querySelector('[data-quiz-explanation]');
      const clearItem = () => {
        options.forEach(other => {
          other.classList.remove('is-correct', 'is-wrong');
          other.setAttribute('aria-pressed', 'false');
        });
        if (feedback) {
          feedback.hidden = true;
          feedback.classList.remove('is-correct', 'is-wrong');
        }
        if (status) status.textContent = '';
        if (explanation) explanation.hidden = true;
      };
      options.forEach(btn => {
        btn.addEventListener('click', () => {
          const chosen = Number(btn.dataset.quizOption);
          clearItem();
          btn.setAttribute('aria-pressed', 'true');
          const correct = chosen === answerIndex;
          btn.classList.add(correct ? 'is-correct' : 'is-wrong');
          if (feedback) {
            feedback.hidden = false;
            feedback.classList.toggle('is-correct', correct);
            feedback.classList.toggle('is-wrong', !correct);
          }
          if (status) status.textContent = correct ? item.dataset.msgCorrect : item.dataset.msgWrong;
          if (explanation) explanation.hidden = !correct;
        });
      });
      resetters.push(clearItem);
    });
  });

  // 4. Decision checker
  document.querySelectorAll('[data-decision-checker]').forEach(checker => {
    const questions = [...checker.querySelectorAll('[data-checker-question]')];
    const pending = checker.querySelector('[data-checker-pending]');
    const outcomes = [...checker.querySelectorAll('[data-checker-outcome]')];
    const fallback = checker.querySelector('[data-checker-default]');
    const selected = {};
    const evaluate = () => {
      if (Object.keys(selected).length < questions.length) return;
      if (pending) pending.hidden = true;
      outcomes.forEach(el => { el.hidden = true; });
      if (fallback) fallback.hidden = true;
      const matched = outcomes.find(el =>
        el.dataset.match.split('&').every(pair => {
          const [k, v] = pair.split('=');
          return selected[k] === v;
        })
      );
      if (matched) matched.hidden = false;
      else if (fallback) fallback.hidden = false;
    };
    questions.forEach(q => {
      const qId = q.dataset.checkerQuestion;
      const buttons = [...q.querySelectorAll('[data-checker-option]')];
      buttons.forEach(btn => {
        btn.addEventListener('click', () => {
          selected[qId] = btn.dataset.checkerOption;
          buttons.forEach(other => other.setAttribute('aria-pressed', String(other === btn)));
          evaluate();
        });
      });
    });
    resetters.push(() => {
      Object.keys(selected).forEach(k => delete selected[k]);
      questions.forEach(q => q.querySelectorAll('[data-checker-option]').forEach(btn => btn.setAttribute('aria-pressed', 'false')));
      outcomes.forEach(el => { el.hidden = true; });
      if (fallback) fallback.hidden = true;
      if (pending) pending.hidden = false;
    });
  });

  // 5. Phase 2: Code Walkthrough
  document.querySelectorAll('[data-code-walkthrough]').forEach(cw => {
    const pillsWrap = cw.querySelector('[data-cw-pills]');
    const pills = [...cw.querySelectorAll('[data-cw-step]')];
    const panels = [...cw.querySelectorAll('[data-cw-panel]')];
    const nav = cw.querySelector('[data-cw-nav]');
    const prevBtn = nav ? nav.querySelector('[data-cw-prev]') : null;
    const nextBtn = nav ? nav.querySelector('[data-cw-next]') : null;
    const counter = nav ? nav.querySelector('[data-cw-counter]') : null;
    const codeLines = [...cw.querySelectorAll('[data-cw-code] li[data-line]')];
    let activeStep = 0;
    const selectStep = (next, focus = false) => {
      if (!panels.length) return;
      activeStep = Math.max(0, Math.min(panels.length - 1, next));
      pills.forEach((pill, i) => {
        const selected = i === activeStep;
        pill.setAttribute('aria-selected', String(selected));
        pill.tabIndex = selected ? 0 : -1;
      });
      panels.forEach((panel, i) => { panel.hidden = i !== activeStep; });
      const activeSet = new Set(
        (panels[activeStep].dataset.activeLines || '')
          .split(',')
          .map(s => s.trim())
          .filter(Boolean)
      );
      codeLines.forEach(li => li.classList.toggle('is-active-line', activeSet.has(li.dataset.line)));
      if (counter) counter.textContent = `${activeStep + 1} / ${panels.length}`;
      if (prevBtn) prevBtn.disabled = activeStep === 0;
      if (nextBtn) nextBtn.disabled = activeStep === panels.length - 1;
      if (focus && pills[activeStep]) pills[activeStep].focus();
    };
    pills.forEach((pill, i) => {
      pill.addEventListener('click', () => selectStep(i));
      pill.addEventListener('keydown', event => {
        const next = {
          ArrowLeft: (i - 1 + pills.length) % pills.length,
          ArrowRight: (i + 1) % pills.length,
          Home: 0,
          End: pills.length - 1,
        }[event.key];
        if (next === undefined) return;
        event.preventDefault();
        selectStep(next, true);
      });
    });
    if (prevBtn) prevBtn.addEventListener('click', () => selectStep(activeStep - 1));
    if (nextBtn) nextBtn.addEventListener('click', () => selectStep(activeStep + 1));
    selectStep(0);
    if (pillsWrap) pillsWrap.hidden = false;
    if (nav) nav.hidden = false;
    resetters.push(() => selectStep(0));
  });

  // 6. Phase 2: Relation Explorer (clickable FK -> PK highlight)
  document.querySelectorAll('[data-relation-explorer]').forEach(explorer => {
    const stages = [...explorer.querySelectorAll('[data-rel-stage]')];
    const clearStage = stage => {
      stage.querySelectorAll('[data-fk-btn]').forEach(btn => {
        btn.setAttribute('aria-pressed', 'false');
        btn.classList.remove('is-fk-active');
      });
      stage.querySelectorAll('.rel-field.is-pk-target').forEach(el => el.classList.remove('is-pk-target'));
      stage.querySelectorAll('.rel-link-chip.is-link-active').forEach(el => el.classList.remove('is-link-active'));
      const banner = stage.querySelector('[data-rel-banner]');
      if (banner) {
        banner.hidden = true;
        banner.textContent = '';
      }
    };
    stages.forEach(stage => {
      const banner = stage.querySelector('[data-rel-banner]');
      const entities = [...stage.querySelectorAll('[data-entity-id]')];
      const chips = [...stage.querySelectorAll('.rel-link-chip')];
      stage.querySelectorAll('[data-fk-btn]').forEach(btn => {
        btn.addEventListener('click', () => {
          const already = btn.getAttribute('aria-pressed') === 'true';
          clearStage(stage);
          if (already) return;
          btn.setAttribute('aria-pressed', 'true');
          btn.classList.add('is-fk-active');
          const refEntity = btn.dataset.refEntity;
          const refField = btn.dataset.refField;
          const srcEntity = btn.dataset.srcEntity;
          const targetEnt = entities.find(ent => ent.dataset.entityId === refEntity);
          if (targetEnt) {
            const targetFld = [...targetEnt.querySelectorAll('[data-field-name]')]
              .find(fld => fld.dataset.fieldName === refField);
            if (targetFld) targetFld.classList.add('is-pk-target');
          }
          chips.forEach(chip => {
            const hit = (chip.dataset.from === srcEntity && chip.dataset.to === refEntity)
              || (chip.dataset.from === refEntity && chip.dataset.to === srcEntity);
            if (hit) chip.classList.add('is-link-active');
          });
          if (banner) {
            const tpl = banner.dataset.tplFk || '{src} -> {dst}';
            banner.textContent = tpl
              .replace('{src}', btn.dataset.srcLabel || `${srcEntity}.${btn.dataset.srcField}`)
              .replace('{dst}', btn.dataset.dstLabel || `${refEntity}.${refField}`);
            banner.hidden = false;
          }
        });
      });
    });
    explorer.addEventListener('lesson-tab-change', () => stages.forEach(clearStage));
    resetters.push(() => stages.forEach(clearStage));
  });

  // 7. Phase 2: Spot and Fix
  document.querySelectorAll('[data-spot-fix]').forEach(widget => {
    widget.querySelectorAll('[data-spot-case]').forEach(sc => {
      const candidates = [...sc.querySelectorAll('[data-spot-candidate]')];
      const feedback = sc.querySelector('[data-spot-feedback]');
      const status = sc.querySelector('[data-spot-status]');
      const reason = sc.querySelector('[data-spot-reason]');
      const diffToggle = sc.querySelector('[data-spot-diff-toggle]');
      const diffBox = sc.querySelector('[data-spot-diff]');
      const clearCase = () => {
        candidates.forEach(btn => {
          btn.classList.remove('is-correct', 'is-wrong');
          btn.setAttribute('aria-pressed', 'false');
        });
        if (feedback) {
          feedback.hidden = true;
          feedback.classList.remove('is-correct', 'is-wrong');
        }
        if (status) status.textContent = '';
        if (reason) reason.hidden = true;
        if (diffBox && diffToggle) {
          diffBox.hidden = true;
          diffToggle.setAttribute('aria-expanded', 'false');
          diffToggle.textContent = diffToggle.dataset.labelShow;
        }
      };
      candidates.forEach(btn => {
        btn.addEventListener('click', () => {
          const isBug = btn.dataset.isBug === 'true';
          candidates.forEach(other => {
            other.classList.remove('is-correct', 'is-wrong');
            other.setAttribute('aria-pressed', 'false');
          });
          btn.setAttribute('aria-pressed', 'true');
          btn.classList.add(isBug ? 'is-correct' : 'is-wrong');
          if (feedback) {
            feedback.hidden = false;
            feedback.classList.toggle('is-correct', isBug);
            feedback.classList.toggle('is-wrong', !isBug);
          }
          if (status) status.textContent = isBug ? sc.dataset.msgCorrect : sc.dataset.msgWrong;
          if (reason) reason.hidden = !isBug;
        });
      });
      if (diffToggle && diffBox) {
        diffToggle.addEventListener('click', () => {
          const open = diffBox.hidden;
          diffBox.hidden = !open;
          diffToggle.setAttribute('aria-expanded', String(open));
          diffToggle.textContent = open ? diffToggle.dataset.labelHide : diffToggle.dataset.labelShow;
        });
      }
      resetters.push(clearCase);
    });
  });

  // 8. Phase 2: Cloze Practice (text & bit_toggle)
  document.querySelectorAll('[data-cloze]').forEach(widget => {
    widget.querySelectorAll('[data-cloze-item]').forEach(item => {
      const blanks = [...item.querySelectorAll('[data-cloze-blank]')];
      const inputs = [...item.querySelectorAll('[data-cloze-input]')];
      const chips = [...item.querySelectorAll('[data-cloze-chip]')];
      const hintBtn = item.querySelector('[data-cloze-hint-btn]');
      const hintsBox = item.querySelector('[data-cloze-hints]');
      const checkBtn = item.querySelector('[data-cloze-check]');
      const revealBtn = item.querySelector('[data-cloze-reveal]');
      const resetBtn = item.querySelector('[data-cloze-reset]');
      const resultBox = item.querySelector('[data-cloze-result]');
      const scoreEl = item.querySelector('[data-cloze-score]');
      let lastInput = null;

      inputs.forEach(inp => {
        inp.addEventListener('focus', () => { lastInput = inp; });
      });
      chips.forEach(chip => {
        chip.addEventListener('click', () => {
          const target = (lastInput && item.contains(lastInput))
            ? lastInput
            : inputs.find(inp => !inp.value.trim()) || inputs[0];
          if (!target) return;
          target.value = chip.dataset.clozeChip || '';
          target.focus();
        });
      });
      item.querySelectorAll('[data-bit-toggle]').forEach(bitBtn => {
        bitBtn.addEventListener('click', () => {
          const next = bitBtn.textContent.trim() === '1' ? '0' : '1';
          bitBtn.textContent = next;
          bitBtn.setAttribute('aria-pressed', String(next === '1'));
        });
      });
      if (hintBtn && hintsBox) {
        hintBtn.addEventListener('click', () => {
          const open = hintsBox.hidden;
          hintsBox.hidden = !open;
          hintBtn.setAttribute('aria-expanded', String(open));
        });
      }
      const parseAnswers = blk => {
        try { return JSON.parse(blk.dataset.answers || '[]'); } catch (_) { return []; }
      };
      const showScore = (ok, total) => {
        if (scoreEl) {
          const tpl = scoreEl.dataset.tplScore || '{ok} / {total}';
          scoreEl.textContent = tpl.replace('{ok}', String(ok)).replace('{total}', String(total));
        }
        if (resultBox) resultBox.hidden = false;
      };
      if (checkBtn) {
        checkBtn.addEventListener('click', () => {
          let ok = 0;
          blanks.forEach(blk => {
            const answers = parseAnswers(blk);
            if (blk.dataset.blankType === 'bit_toggle') {
              const val = [...blk.querySelectorAll('[data-bit-toggle]')].map(b => b.textContent.trim()).join('');
              const match = answers.includes(val);
              blk.classList.toggle('is-correct', match);
              blk.classList.toggle('is-wrong', !match);
              if (match) ok += 1;
            } else {
              const inp = blk.querySelector('[data-cloze-input]');
              if (!inp) return;
              const raw = inp.value.trim();
              const cs = blk.dataset.caseSensitive === 'true';
              const match = raw !== '' && answers.some(a => cs ? a === raw : a.toLowerCase() === raw.toLowerCase());
              inp.classList.toggle('is-correct', match);
              inp.classList.toggle('is-wrong', !match);
              if (match) ok += 1;
            }
          });
          showScore(ok, blanks.length);
        });
      }
      if (revealBtn) {
        revealBtn.addEventListener('click', () => {
          blanks.forEach(blk => {
            const ans = parseAnswers(blk)[0] || '';
            if (blk.dataset.blankType === 'bit_toggle') {
              const bits = [...blk.querySelectorAll('[data-bit-toggle]')];
              bits.forEach((b, idx) => {
                const ch = ans[idx] === '1' ? '1' : '0';
                b.textContent = ch;
                b.setAttribute('aria-pressed', String(ch === '1'));
              });
              blk.classList.remove('is-wrong');
              blk.classList.add('is-correct');
            } else {
              const inp = blk.querySelector('[data-cloze-input]');
              if (inp) {
                inp.value = ans;
                inp.classList.remove('is-wrong');
                inp.classList.add('is-correct');
              }
            }
          });
          showScore(blanks.length, blanks.length);
        });
      }
      const clearCloze = () => {
        blanks.forEach(blk => {
          if (blk.dataset.blankType === 'bit_toggle') {
            blk.classList.remove('is-correct', 'is-wrong');
            blk.querySelectorAll('[data-bit-toggle]').forEach(b => {
              b.textContent = '0';
              b.setAttribute('aria-pressed', 'false');
            });
          } else {
            const inp = blk.querySelector('[data-cloze-input]');
            if (inp) {
              inp.value = '';
              inp.classList.remove('is-correct', 'is-wrong');
            }
          }
        });
        if (resultBox) resultBox.hidden = true;
        if (hintsBox && hintBtn) {
          hintsBox.hidden = true;
          hintBtn.setAttribute('aria-expanded', 'false');
        }
      };
      if (resetBtn) resetBtn.addEventListener('click', clearCloze);
      resetters.push(clearCloze);
    });
  });

  // 9. Phase 2: Upgraded Action Checklist (localStorage + owner filter + progress bar)
  document.querySelectorAll('[data-action]').forEach(input => {
    const id = reportKey + ':' + input.dataset.action;
    try { const saved = localStorage.getItem(id); if (saved !== null) input.checked = saved === 'true'; } catch (_) {}
    input.addEventListener('change', () => { try { localStorage.setItem(id, String(input.checked)); } catch (_) {} });
  });
  document.querySelectorAll('[data-checklist-widget]').forEach(widget => {
    const summaryEl = widget.querySelector('[data-checklist-summary]');
    const barEl = widget.querySelector('[data-checklist-bar]');
    const items = [...widget.querySelectorAll('.checklist > li')];
    const filterBtns = [...widget.querySelectorAll('[data-owner-filter]')];
    const updateProgress = () => {
      const visible = items.filter(li => !li.hidden);
      const done = visible.filter(li => {
        const cb = li.querySelector('input[type="checkbox"]');
        return cb && cb.checked;
      }).length;
      const total = visible.length;
      const pct = total ? Math.round((done / total) * 100) : 0;
      if (summaryEl) {
        const tpl = summaryEl.dataset.tplProgress || '{done} / {total} ({pct}%)';
        summaryEl.textContent = tpl
          .replace('{done}', String(done))
          .replace('{total}', String(total))
          .replace('{pct}', String(pct));
      }
      if (barEl) barEl.style.width = `${pct}%`;
    };
    items.forEach(li => {
      const cb = li.querySelector('input[type="checkbox"]');
      if (cb) cb.addEventListener('change', updateProgress);
    });
    filterBtns.forEach(btn => {
      btn.addEventListener('click', () => {
        const owner = btn.dataset.ownerFilter || '';
        filterBtns.forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
        items.forEach(li => {
          li.hidden = owner !== '' && (li.dataset.owner || '') !== owner;
        });
        updateProgress();
      });
    });
    updateProgress();
  });

  // 10. Phase 3: Chapter Collapse & Global Collapse/Expand All
  const chapterSections = [...document.querySelectorAll('section[data-chapter-id]')];
  const collapseAllBtn = document.querySelector('[data-collapse-all]');
  const setChapterExpanded = (section, expanded) => {
    const body = section.querySelector('[data-chapter-body]');
    const btn = section.querySelector('[data-chapter-toggle]');
    if (body) body.hidden = !expanded;
    if (btn) {
      btn.setAttribute('aria-expanded', String(expanded));
      btn.textContent = expanded ? btn.dataset.labelCollapse : btn.dataset.labelExpand;
    }
  };
  const syncCollapseAll = () => {
    if (!collapseAllBtn) return;
    const allCollapsed = chapterSections.length > 0 && chapterSections.every(sec => {
      const body = sec.querySelector('[data-chapter-body]');
      return body && body.hidden;
    });
    collapseAllBtn.dataset.state = allCollapsed ? 'collapsed' : 'expanded';
    collapseAllBtn.setAttribute('aria-pressed', String(allCollapsed));
    collapseAllBtn.textContent = allCollapsed
      ? collapseAllBtn.dataset.labelExpand
      : collapseAllBtn.dataset.labelCollapse;
  };
  chapterSections.forEach(sec => {
    const btn = sec.querySelector('[data-chapter-toggle]');
    const body = sec.querySelector('[data-chapter-body]');
    if (btn && body) {
      btn.addEventListener('click', () => {
        setChapterExpanded(sec, body.hidden);
        syncCollapseAll();
      });
    }
  });
  if (collapseAllBtn) {
    collapseAllBtn.addEventListener('click', () => {
      const expand = collapseAllBtn.dataset.state === 'collapsed';
      chapterSections.forEach(sec => setChapterExpanded(sec, expand));
      syncCollapseAll();
    });
  }

  // 11. Phase 3: Sidebar TOC, Mobile Drawer, Unit Collapse, Active Tracking
  const tocToggle = document.querySelector('[data-toc-toggle]');
  const tocClose = document.querySelector('[data-toc-close]');
  const tocBackdrop = document.querySelector('[data-toc-backdrop]');
  const closeDrawer = () => {
    document.body.dataset.tocOpen = '';
    if (tocBackdrop) tocBackdrop.hidden = true;
    if (tocToggle && window.innerWidth < 1024) tocToggle.setAttribute('aria-expanded', 'false');
  };
  if (tocToggle) {
    tocToggle.setAttribute('aria-expanded', String(window.innerWidth >= 1024));
    tocToggle.addEventListener('click', () => {
      if (window.innerWidth >= 1024) {
        const collapsed = document.body.dataset.tocCollapsed !== 'true';
        document.body.dataset.tocCollapsed = collapsed ? 'true' : '';
        tocToggle.setAttribute('aria-expanded', String(!collapsed));
      } else {
        const open = document.body.dataset.tocOpen !== 'true';
        document.body.dataset.tocOpen = open ? 'true' : '';
        if (tocBackdrop) tocBackdrop.hidden = !open;
        tocToggle.setAttribute('aria-expanded', String(open));
      }
    });
  }
  if (tocClose) tocClose.addEventListener('click', closeDrawer);
  if (tocBackdrop) tocBackdrop.addEventListener('click', closeDrawer);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && document.body.dataset.tocOpen === 'true') closeDrawer();
  });
  document.querySelectorAll('[data-toc-unit-toggle]').forEach(btn => {
    btn.addEventListener('click', () => {
      const list = document.getElementById(btn.getAttribute('aria-controls') || '');
      if (!list) return;
      const open = list.hidden;
      list.hidden = !open;
      btn.setAttribute('aria-expanded', String(open));
    });
  });

  const navigateChapter = (link, event) => {
    const id = link.hash ? link.hash.slice(1) : link.dataset.tocLink;
    const section = id ? document.getElementById(id) : null;
    if (section) {
      setChapterExpanded(section, true);
      syncCollapseAll();
    }
    closeDrawer();
    if (parent !== window && section) {
      event.preventDefault();
      parent.postMessage({ type: 'meetingbro-report-chapter', offset: section.offsetTop }, '*');
    }
  };
  document.querySelectorAll('.recording-line a, [data-toc-link]').forEach(link => {
    link.addEventListener('click', event => navigateChapter(link, event));
  });

  const tocLinks = [...document.querySelectorAll('[data-toc-link]')];
  if ('IntersectionObserver' in window && tocLinks.length && chapterSections.length) {
    const setActiveToc = chapterId => {
      tocLinks.forEach(link => {
        const active = link.dataset.tocLink === chapterId;
        link.classList.toggle('is-active', active);
        if (active) link.setAttribute('aria-current', 'location');
        else link.removeAttribute('aria-current');
      });
    };
    const observer = new IntersectionObserver(entries => {
      const visible = entries.find(e => e.isIntersecting);
      if (visible) setActiveToc(visible.target.id);
    }, { rootMargin: '-20% 0px -65% 0px' });
    chapterSections.forEach(sec => observer.observe(sec));
  }

  // 12. Phase 3: Chapter Mastery Tracking (localStorage)
  const masteryBtns = [...document.querySelectorAll('[data-mastery-toggle]')];
  const masteryText = document.querySelector('[data-mastery-text]');
  const masteryFill = document.querySelector('[data-mastery-fill]');
  const masteryKey = reportKey + ':mastered';
  let masteredSet = new Set();
  try {
    const raw = localStorage.getItem(masteryKey);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) masteredSet = new Set(parsed);
    }
  } catch (_) {}
  const syncMastery = () => {
    const total = masteryBtns.length;
    let done = 0;
    masteryBtns.forEach(btn => {
      const cid = btn.dataset.masteryToggle;
      const isDone = masteredSet.has(cid);
      if (isDone) done += 1;
      btn.setAttribute('aria-pressed', String(isDone));
      const check = document.querySelector(`[data-toc-check="${cid}"]`);
      if (check) check.classList.toggle('is-mastered', isDone);
    });
    if (masteryText) {
      const tpl = masteryText.dataset.tplMastery || 'Mastered {done} / {total}';
      masteryText.textContent = tpl
        .replace('{done}', String(done))
        .replace('{total}', String(total));
    }
    if (masteryFill) {
      masteryFill.style.width = total ? `${Math.round((done / total) * 100)}%` : '0%';
    }
  };
  masteryBtns.forEach(btn => {
    btn.addEventListener('click', () => {
      const cid = btn.dataset.masteryToggle;
      if (masteredSet.has(cid)) masteredSet.delete(cid);
      else masteredSet.add(cid);
      try { localStorage.setItem(masteryKey, JSON.stringify([...masteredSet])); } catch (_) {}
      syncMastery();
    });
  });
  syncMastery();

  // 13. Phase 3: Debounced Instant Search + Category Filter
  const searchInput = document.querySelector('[data-search-input]');
  const catButtons = [...document.querySelectorAll('[data-cat-filter]')];
  const filterCount = document.querySelector('[data-filter-count]');
  const filterEmpty = document.querySelector('[data-filter-empty]');
  const filterReset = document.querySelector('[data-filter-reset]');
  const blockIndex = [...document.querySelectorAll('article.block[data-block-type]')].map(el => ({
    el,
    moduleEl: el.closest('.module'),
    sectionEl: el.closest('section[data-chapter-id]'),
    cats: new Set((el.dataset.blockCats || '').split(/\s+/).filter(Boolean)),
    text: (el.textContent || '').toLowerCase(),
  }));
  const moduleList = [...new Set(blockIndex.map(b => b.moduleEl).filter(Boolean))];
  let activeCat = 'all';
  const applyFilter = () => {
    const query = (searchInput ? searchInput.value : '').trim().toLowerCase();
    const filtering = activeCat !== 'all' || query !== '';
    let matchedCount = 0;
    blockIndex.forEach(item => {
      const catOk = activeCat === 'all' || item.cats.has(activeCat);
      const textOk = !query || item.text.includes(query);
      const match = catOk && textOk;
      item.el.hidden = !match;
      if (match) matchedCount += 1;
    });
    moduleList.forEach(mod => {
      const hasVisible = [...mod.querySelectorAll('article.block')].some(b => !b.hidden);
      mod.hidden = !hasVisible;
    });
    chapterSections.forEach(sec => {
      const hasVisible = [...sec.querySelectorAll('.module')].some(m => !m.hidden);
      sec.hidden = !hasVisible;
      if (filtering && hasVisible) setChapterExpanded(sec, true);
      const tocLi = document.querySelector(`[data-toc-item="${sec.id}"]`);
      if (tocLi) tocLi.classList.toggle('is-muted', !hasVisible);
    });
    if (filtering) syncCollapseAll();
    if (filterEmpty) filterEmpty.hidden = matchedCount > 0 || blockIndex.length === 0;
    if (filterCount) {
      filterCount.hidden = !filtering;
      if (filtering) {
        const tpl = filterCount.dataset.tplCount || '{n} / {total}';
        filterCount.textContent = tpl
          .replace('{n}', String(matchedCount))
          .replace('{total}', String(blockIndex.length));
      }
    }
    sendHeight();
  };
  let searchTimer = null;
  if (searchInput) {
    searchInput.addEventListener('input', () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(applyFilter, 120);
    });
  }
  catButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      activeCat = btn.dataset.catFilter || 'all';
      catButtons.forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
      applyFilter();
    });
  });
  if (filterReset) {
    filterReset.addEventListener('click', () => {
      if (searchInput) searchInput.value = '';
      activeCat = 'all';
      catButtons.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.catFilter === 'all')));
      applyFilter();
    });
  }

  // 14. Phase 3: Global Exam Mode (溫書自測模式) + click-to-peek
  const examBtn = document.querySelector('[data-exam-mode-toggle]');
  const peekTargets = [...document.querySelectorAll(
    '.block-correction_diff .right, .block-correction_diff .explanation, .lesson-hint'
  )];
  peekTargets.forEach(el => {
    el.addEventListener('click', () => {
      if (document.body.dataset.examMode === 'true') {
        el.classList.toggle('is-exam-revealed');
      }
    });
  });
  if (examBtn) {
    examBtn.addEventListener('click', () => {
      const nextOn = document.body.dataset.examMode !== 'true';
      document.body.dataset.examMode = nextOn ? 'true' : '';
      examBtn.setAttribute('aria-pressed', String(nextOn));
      examBtn.textContent = nextOn ? examBtn.dataset.labelOff : examBtn.dataset.labelOn;
      peekTargets.forEach(el => el.classList.remove('is-exam-revealed'));
      if (nextOn) {
        resetters.forEach(fn => { try { fn(); } catch (_) {} });
      }
    });
  }

  // 15. Sandboxed iframe ResizeObserver
  const sendHeight = () => {
    if (parent !== window && mainEl) {
      parent.postMessage({
        type: 'meetingbro-report-height',
        height: Math.ceil(mainEl.getBoundingClientRect().height) + 48,
      }, '*');
    }
  };
  if (mainEl) {
    if ('ResizeObserver' in window) new ResizeObserver(sendHeight).observe(mainEl);
    sendHeight();
  }
})();
